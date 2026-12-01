"""Three cached camera streams recorded on one action-triggered timeline.

Encoding runs outside the control thread. Constant-rate playback uses the latest
received image; per-frame records expose repeated images and source timestamps.
Camera clocks are not claimed to be hardware synchronized.
"""
from datetime import datetime
import json
import os
from pathlib import Path
import select
import shutil
import subprocess
import threading
import time
from zoneinfo import ZoneInfo

from .agent_contracts import AgentError
from .agent_memory import write_json

CAMERAS = ('head', 'hand_left', 'hand_right')


class UnavailableRecorder:
    """Preserve timing and a visible recording failure without gating motion."""
    def __init__(self, directory, task, fps, error):
        self.directory, self.task, self.fps = Path(directory), task, fps
        self.started_monotonic = self.started_unix = None
        self.ended_monotonic = self.ended_unix = None
        self.closed = False
        self.errors = [{'error': str(error), 'phase': 'recording_setup'}]

    def begin_action(self):
        if not self.closed and self.started_monotonic is None:
            self.started_monotonic, self.started_unix = time.monotonic(), time.time()

    def status(self):
        return dict(task=self.task, timezone='Asia/Shanghai', fps=self.fps,
            state='closed' if self.closed else 'unavailable',
            execution_dependency=False, recording_complete=False, streams={},
            started_unix_s=self.started_unix, ended_unix_s=self.ended_unix,
            duration_s=(self.ended_monotonic or time.monotonic())-self.started_monotonic
                if self.started_monotonic is not None else 0., errors=list(self.errors))

    def close(self):
        if not self.closed:
            self.ended_monotonic, self.ended_unix = time.monotonic(), time.time()
            self.closed = True
            try:
                self.directory.mkdir(parents=True, exist_ok=True)
                # A failed constructor may already have saved a partial manifest.
                write_json(self.directory/'recording_failure.json', self.status())
            except OSError as exc:
                self.errors.append({'error': str(exc), 'phase': 'recording_manifest'})
        return self.status()


class ThreeCameraRecorder:
    def __init__(self, source, directory, task, fps=15):
        if type(fps) is not int or not 1 <= fps <= 30:
            raise ValueError('Recording fps must be an integer from 1 to 30')
        if not shutil.which('ffmpeg'):
            raise ValueError('ffmpeg is required for video recording')
        self.source, self.directory = source, Path(directory)
        self.task, self.fps = task, fps
        self.directory.mkdir(parents=True, exist_ok=True)
        if (self.directory/'recording.json').exists() or any((self.directory/f'{c}.mp4').exists() for c in CAMERAS):
            raise ValueError('Recording directory already contains a trial')
        self.trigger, self.stop_event = threading.Event(), threading.Event()
        self.started_monotonic = self.started_unix = self.ended_monotonic = self.ended_unix = None
        self.closed = False
        self.errors, self.workers, self.encoders, self.logs = [], [], {}, {}
        self.streams = {}
        first = self._fresh_frames()
        time.sleep(.12)
        current = self._fresh_frames()
        for camera in CAMERAS:
            if first[camera]['packet_identity'] == current[camera]['packet_identity']:
                raise ValueError(f'{camera}: no advancing camera frames; recording not armed')
        try:
            from .g1_perception_worker import decode_frame
            import cv2
            cv2.setNumThreads(1)
            for camera in CAMERAS:
                row = current[camera]
                decode_frame(row)  # Validate formats before any physical action.
                width, height = row['width'], row['height']
                if width % 2 or height % 2:
                    raise ValueError('H.264 recording requires even camera dimensions')
                self.streams[camera] = dict(video=f'{camera}.mp4', timestamps=f'{camera}_timestamps.jsonl',
                    width=width, height=height, frames=0, repeated_frames=0, maximum_source_age_s=0., unavailable_frames=0,
                    last_source_received_monotonic_s=row['received_monotonic_s'], source_unavailable=False)
                log = (self.directory/f'{camera}_encoder.log').open('wb')
                self.logs[camera] = log
                self.encoders[camera] = subprocess.Popen([
                    'ffmpeg', '-hide_banner', '-loglevel', 'error', '-nostdin', '-n',
                    '-threads', '1', '-filter_threads', '1', '-f', 'rawvideo',
                    '-pixel_format', 'rgb24', '-video_size', f'{width}x{height}',
                    '-framerate', str(fps), '-i', 'pipe:0', '-an', '-c:v', 'libx264',
                    '-preset', 'ultrafast', '-crf', '20', '-threads', '1',
                    '-pix_fmt', 'yuv420p', '-movflags', '+faststart', str(self.directory/f'{camera}.mp4')],
                    stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log, bufsize=0)
                os.set_blocking(self.encoders[camera].stdin.fileno(), False)
            for camera in CAMERAS:
                thread = threading.Thread(target=self._record, args=(camera,), name=f'video-{camera}', daemon=True)
                self.workers.append(thread)
                thread.start()
            self._save()
        except BaseException:
            self.close()
            raise

    def _fresh_frames(self):
        frames, now = self.source(), time.monotonic()
        for camera in CAMERAS:
            if camera not in frames or not 0 <= now-frames[camera]['received_monotonic_s'] <= .5:
                raise ValueError(f'{camera}: fresh video frames unavailable')
        return frames

    def assert_healthy(self):
        if self.errors or self.closed:
            raise AgentError('recording_unavailable', str(self.errors or 'Recording has ended'))
        try:self._fresh_frames()
        except ValueError as exc:raise AgentError('recording_unavailable', str(exc)) from exc
        for camera, process in self.encoders.items():
            if process.poll() is not None:
                raise AgentError('recording_unavailable', f'{camera}: encoder exited')

    def begin_action(self):
        """Only signal the first action. No camera reads, health checks or I/O."""
        if not self.closed and not self.trigger.is_set():
            self.started_monotonic, self.started_unix = time.monotonic(), time.time()
            self.trigger.set()

    def _write_frame(self, process, rgb):
        """Bound a stalled encoder locally; never build an unbounded backlog."""
        payload = memoryview(rgb.tobytes())
        deadline = time.monotonic() + .25
        while payload:
            remaining = deadline-time.monotonic()
            if remaining <= 0 or not select.select([], [process.stdin], [], remaining)[1]:
                raise TimeoutError('Encoder write exceeded 250 ms; this camera recording stopped')
            try:
                written = os.write(process.stdin.fileno(), payload)
            except BlockingIOError:
                continue
            if not written:
                raise BrokenPipeError('Encoder pipe closed')
            payload = payload[written:]

    def _record(self, camera):
        from .g1_perception_worker import decode_frame
        process = self.encoders[camera]
        info = self.streams[camera]
        try:
            self.trigger.wait()
            if self.started_monotonic is None:
                return
            previous = None
            rgb = None
            with (self.directory/info['timestamps']).open('x') as timestamps:
                while not self.stop_event.is_set():
                    index = info['frames']
                    due = self.started_monotonic + index/self.fps
                    if self.stop_event.wait(max(0., due-time.monotonic())):
                        break
                    if time.monotonic()-due > .5:
                        raise TimeoutError('Encoder fell over 500 ms behind; no catch-up burst queued')
                    source_error = None
                    try:
                        row = self.source().get(camera)
                    except Exception as exc:
                        row, source_error = None, str(exc)
                    observed = time.monotonic()
                    valid = row is not None and 0 <= observed-row['received_monotonic_s'] <= .5
                    info['source_unavailable'] = not valid
                    if row:
                        info['last_source_received_monotonic_s'] = row['received_monotonic_s']
                    identity = row['packet_identity'] if valid else None
                    repeated = identity == previous
                    if not valid:
                        import cv2
                        import numpy as np
                        rgb = np.zeros((info['height'], info['width'], 3), np.uint8)
                        cv2.putText(rgb, 'CAMERA FRAME UNAVAILABLE', (20, info['height']//2),
                                    cv2.FONT_HERSHEY_SIMPLEX, .7, (255,255,255), 2)
                    elif not repeated:
                        rgb = decode_frame(row)
                    if rgb.shape != (info['height'], info['width'], 3):
                        raise ValueError(f'{camera}: camera dimensions changed')
                    self._write_frame(process, rgb)
                    age = observed-row['received_monotonic_s'] if row else 0.
                    timestamps.write(json.dumps(dict(frame_index=index, video_time_s=index/self.fps,
                        scheduled_monotonic_s=due, sampled_monotonic_s=observed,
                        sampled_unix_s=self.started_unix+observed-self.started_monotonic,
                        source_received_monotonic_s=row['received_monotonic_s'] if row else None,
                        source_timestamp_raw=row.get('source_timestamp_raw') if row else None,
                        packet_identity=identity, repeated_source_frame=repeated,
                        camera_frame_available=valid,
                        source_error=source_error,
                        scheduling_lateness_s=max(0., observed-due)))+'\n')
                    info['frames'] += 1
                    info['repeated_frames'] += int(repeated)
                    info['unavailable_frames'] += int(not valid)
                    info['maximum_source_age_s'] = max(info['maximum_source_age_s'], age)
                    previous = identity
                    if index % self.fps == 0:
                        timestamps.flush()
        except Exception as exc:
            self.errors.append({'camera': camera, 'error': str(exc)})
        finally:
            try:
                process.stdin.close()
                code = process.wait(timeout=5)
                if code and self.started_monotonic is not None:
                    self.errors.append({'camera': camera, 'encoder_exit_code': code})
            except (OSError, subprocess.TimeoutExpired) as exc:
                process.kill()
                process.wait()
                self.errors.append({'camera': camera, 'error': str(exc)})

    def status(self):
        active_errors=[]
        if not self.closed:
            now = time.monotonic()
            for camera, info in self.streams.items():
                if info['source_unavailable'] or not 0 <= now-info['last_source_received_monotonic_s'] <= .5:
                    active_errors.append({'camera':camera, 'error':'Fresh recording frame unavailable',
                                          'transient_source_unavailable':True})
        return dict(task=self.task, timezone='Asia/Shanghai', fps=self.fps, codec='h264',
            state='closed' if self.closed else ('recording' if self.started_monotonic is not None else 'armed'),
            start_trigger='immediately_before_first_actuator_command',
            started_unix_s=self.started_unix, ended_unix_s=self.ended_unix,
            started_at=datetime.fromtimestamp(self.started_unix, ZoneInfo('Asia/Shanghai')).isoformat() if self.started_unix else None,
            duration_s=(self.ended_monotonic or time.monotonic())-self.started_monotonic if self.started_monotonic else 0.,
            common_host_timeline=True, hardware_camera_clock_sync_verified=False,
            execution_dependency=False, encoder_write_timeout_s=.25, maximum_encoder_backlog_s=.5,
            sampling='latest_received_frame_at_fixed_playback_rate',
            streams={c: dict(s) for c,s in self.streams.items()}, errors=list(self.errors)+active_errors,
            unavailable_frames=sum(s['unavailable_frames'] for s in self.streams.values()),
            recording_complete=self.closed and self.started_monotonic is not None and not self.errors
                and len(self.streams)==3 and all(s['frames']>0 and s['unavailable_frames']==0 for s in self.streams.values()))

    def _save(self):
        write_json(self.directory/'recording.json', self.status())

    def close(self):
        if self.closed:
            return self.status()
        self.ended_monotonic, self.ended_unix = time.monotonic(), time.time()
        self.stop_event.set()
        self.trigger.set()
        for worker in self.workers:
            worker.join(timeout=6)
        for camera, process in self.encoders.items():
            if process.poll() is None:
                process.kill()
                process.wait()
                if self.started_monotonic is not None:
                    self.errors.append({'camera': camera, 'error': 'Encoder shutdown timed out'})
            if process.stdin and not process.stdin.closed:
                process.stdin.close()
        for worker in self.workers:
            worker.join(timeout=1)
        for log in self.logs.values():
            log.close()
        self.closed = True
        self._save()
        return self.status()
