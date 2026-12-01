"""Recording lifecycle and playable three-view output, with synthetic cameras."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from gpt_g1.g1_video import CAMERAS, ThreeCameraRecorder


def frames():
    now=time.monotonic()
    identity=int(now*30)
    image=np.zeros((48,64,3),dtype=np.uint8)
    image[:,:,0]=identity%255
    image[:,20:40,1]=180
    return {camera:dict(packet_identity=(identity,identity,identity), received_monotonic_s=now,
        width=64,height=48,encoding='UNCOMPRESSED',color_format='RGB',payload=image.tobytes(),
        source_timestamp_raw=identity) for camera in CAMERAS}


class VideoTests(unittest.TestCase):
    def test_trigger_to_stop_produces_three_decodable_timed_videos(self):
        with tempfile.TemporaryDirectory() as directory:
            recorder=ThreeCameraRecorder(frames,directory,'subtask_01_marker',15)
            try:
                time.sleep(.15)
                self.assertEqual(recorder.status()['state'],'armed')
                self.assertTrue(all(s['frames']==0 for s in recorder.streams.values()))
                before=time.time()
                recorder.begin_action()
                first_start=recorder.started_unix
                time.sleep(.3)
                recorder.begin_action()
                self.assertEqual(recorder.started_unix,first_start)
                time.sleep(.4)
            finally:
                result=recorder.close()
            self.assertTrue(result['recording_complete'],result)
            self.assertGreaterEqual(result['started_unix_s'],before)
            self.assertFalse(result['hardware_camera_clock_sync_verified'])
            for camera in CAMERAS:
                video=Path(directory)/f'{camera}.mp4'
                probe=json.loads(subprocess.check_output(['ffprobe','-v','error','-select_streams','v:0',
                    '-show_entries','stream=nb_frames,duration,codec_name,width,height','-of','json',str(video)]))['streams'][0]
                self.assertEqual(probe['codec_name'],'h264')
                self.assertGreater(int(probe['nb_frames']),5)
                self.assertAlmostEqual(float(probe['duration']),result['duration_s'],delta=.2)
                subprocess.run(['ffmpeg','-v','error','-i',str(video),'-f','null','-'],check=True,
                               stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
                rows=[json.loads(x) for x in (Path(directory)/f'{camera}_timestamps.jsonl').read_text().splitlines()]
                self.assertEqual(len(rows),int(probe['nb_frames']))
                self.assertTrue(all(r['sampled_monotonic_s']>=recorder.started_monotonic for r in rows))
                self.assertEqual(rows[0]['scheduled_monotonic_s'],recorder.started_monotonic)
            self.assertEqual(recorder.close(),result)
            with self.assertRaises(ValueError): ThreeCameraRecorder(frames,directory,'overwrite')

    def test_cancel_before_action_does_not_record_preparation(self):
        with tempfile.TemporaryDirectory() as directory:
            recorder=ThreeCameraRecorder(frames,directory,'cancelled')
            result=recorder.close()
            self.assertIsNone(result['started_unix_s'])
            self.assertFalse(result['recording_complete'])
            self.assertTrue(all(s['frames']==0 for s in result['streams'].values()))

    def test_missing_or_frozen_camera_is_rejected_before_arming(self):
        with tempfile.TemporaryDirectory() as directory:
            def missing():
                sample=frames();del sample['hand_right'];return sample
            with self.assertRaises(ValueError):ThreeCameraRecorder(missing,directory,'missing')
            def frozen():
                sample=frames()
                for row in sample.values():row['packet_identity']=(1,1,1)
                return sample
            with self.assertRaises(ValueError):ThreeCameraRecorder(frozen,directory,'frozen')

    def test_camera_failure_does_not_block_the_next_action(self):
        with tempfile.TemporaryDirectory() as directory:
            failed=[False]
            def source():return {} if failed[0] else frames()
            recorder=ThreeCameraRecorder(source,directory,'interrupted')
            recorder.begin_action();time.sleep(.25);failed[0]=True
            time.sleep(.15)
            recorder.begin_action()
            result=recorder.close()
            self.assertFalse(result['recording_complete'])
            self.assertGreater(result['unavailable_frames'],0)

    def test_action_trigger_never_reads_camera_or_checks_encoder(self):
        with tempfile.TemporaryDirectory() as directory:
            recorder=ThreeCameraRecorder(frames,directory,'nonblocking_trigger')
            try:
                with patch.object(recorder,'assert_healthy',side_effect=AssertionError('health on motion path')),\
                     patch.object(recorder,'_fresh_frames',side_effect=AssertionError('camera on motion path')):
                    recorder.begin_action()
                    first=recorder.started_monotonic
                    recorder.begin_action()
                    self.assertEqual(recorder.started_monotonic,first)
            finally:
                recorder.close()

    def test_full_encoder_pipe_has_a_bounded_write_and_no_queue(self):
        read_fd,write_fd=os.pipe()
        os.set_blocking(write_fd,False)
        process=SimpleNamespace(stdin=os.fdopen(write_fd,'wb',buffering=0))
        recorder=ThreeCameraRecorder.__new__(ThreeCameraRecorder)
        try:
            while True:
                try:os.write(write_fd,b'x'*65536)
                except BlockingIOError:break
            started=time.monotonic()
            with self.assertRaises(TimeoutError):
                recorder._write_frame(process,np.zeros((48,64,3),np.uint8))
            self.assertLess(time.monotonic()-started,.6)
        finally:
            process.stdin.close();os.close(read_fd)

    def test_one_failed_encoder_does_not_end_other_cameras_or_actions(self):
        with tempfile.TemporaryDirectory() as directory:
            recorder=ThreeCameraRecorder(frames,directory,'encoder_failure')
            try:
                recorder.begin_action();time.sleep(.15)
                recorder.encoders['head'].kill()
                recorder.encoders['head'].wait(timeout=2)
                count=recorder.streams['hand_left']['frames']
                time.sleep(.25)
                recorder.begin_action()
                self.assertGreater(recorder.streams['hand_left']['frames'],count)
                self.assertTrue(recorder.status()['errors'])
            finally:
                result=recorder.close()
            self.assertFalse(result['recording_complete'])

    def test_source_exception_becomes_visible_gap_and_can_recover(self):
        failed=[False]
        def source():
            if failed[0]:raise OSError('temporary camera read failure')
            return frames()
        with tempfile.TemporaryDirectory() as directory:
            recorder=ThreeCameraRecorder(source,directory,'source_error')
            try:
                recorder.begin_action();time.sleep(.15)
                failed[0]=True;time.sleep(.2)
                recorder.begin_action()
                failed[0]=False;time.sleep(.2)
            finally:
                result=recorder.close()
            self.assertFalse(result['recording_complete'])
            self.assertFalse(result['errors'])
            for camera in CAMERAS:
                rows=[json.loads(x) for x in (Path(directory)/f'{camera}_timestamps.jsonl').read_text().splitlines()]
                self.assertTrue(any(row['source_error'] for row in rows))
                self.assertTrue(rows[-1]['camera_frame_available'])

    def test_transient_gap_keeps_encoder_and_timeline_but_marks_incomplete(self):
        with tempfile.TemporaryDirectory() as directory:
            failed=[False]
            def source():return {} if failed[0] else frames()
            recorder=ThreeCameraRecorder(source,directory,'transient')
            recorder.begin_action();time.sleep(.15)
            encoders=dict(recorder.encoders);failed[0]=True;time.sleep(.2)
            self.assertTrue(recorder.status()['errors'])
            failed[0]=False;time.sleep(.2)
            recorder.assert_healthy()
            self.assertEqual(recorder.encoders,encoders)
            result=recorder.close()
            self.assertFalse(result['recording_complete'])
            self.assertFalse(result['errors'])
            self.assertGreater(result['unavailable_frames'],0)


if __name__=='__main__':unittest.main()
