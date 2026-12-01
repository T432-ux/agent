import unittest
import tempfile
from pathlib import Path
from types import SimpleNamespace
import numpy as np

from gpt_g1.g1_rgbd import (matched_rgbd, stream_status, SourcePairingPolicy,
    configured_pairing_policies, configured_stream_geometry, frame_stream_geometry)
from gpt_g1.g1_backend import G1Backend
from gpt_g1.g1_feedback import EvidenceStore
from gpt_g1.g1_perception import ObjectTrack, ResultDetectors


class RGBDTests(unittest.TestCase):
    def test_hash_bound_stream_facts_do_not_authorize_robot_or_contact_geometry(self):
        import hashlib
        import json
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'stream.json'
            profile = {'stream_contract_verified': True,
                'device_binding': {'camera': 'hand_left', 'sensor_serial': '1234'},
                'verification': {'depth_scale': 'synthetic', 'rgb_depth_registration': 'synthetic'},
                'camera_geometry': {'width': 848, 'height': 480, 'matrix': [[430,0,424],[0,430,240],[0,0,1]],
                    'distortion': [], 'base_from_camera': np.eye(4).tolist(), 'depth_scale_m': .0001,
                    'calibration_id': 'synthetic', 'validated_for_device': False, 'rgb_depth_registered': True}}
            path.write_text(json.dumps(profile))
            config = {'camera_topics': {'hand_left': '/camera/hand_left_color'},
                'rgbd_stream_geometry': {'hand_left': {'profile': str(path), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}}}
            contracts = configured_stream_geometry(config)
            rgb, depth = self.wrist_rows()
            facts = frame_stream_geometry(contracts, 'hand_left', rgb, depth)
            self.assertEqual(facts['depth_scale_m'], .0001)
            self.assertTrue(facts['depth_scale_verified'])
            self.assertFalse(facts['camera_to_robot_verified'])
            self.assertFalse(facts['tool_contact_verified'])
            config['rgbd_pairing'] = {'hand_left': {'sensor_serial': '5678', 'width': 848, 'height': 480}}
            with self.assertRaisesRegex(ValueError, 'different wrist devices'):
                configured_stream_geometry(config)
            config.pop('rgbd_pairing')
            depth['width'] = 424
            with self.assertRaises(ValueError):
                frame_stream_geometry(contracts, 'hand_left', rgb, depth)
            path.write_text(json.dumps(dict(profile, stream_contract_verified=False)))
            with self.assertRaisesRegex(ValueError, 'changed'):
                configured_stream_geometry(config)

    def row(self, seq, source, receipt):
        return {"packet_identity": (seq, source + 10, source), "source_timestamp_raw": source,
                "received_monotonic_s": receipt}

    def wrist_policy(self):
        return SourcePairingPolicy('hand_left', 848, 480, 1_000_000, '1234', 'a'*64, 'synthetic publisher fixture')

    def wrist_rows(self, delta=-303872):
        rgb = self.row(40, 1773034168194829824, 10.)
        depth = self.row(40, rgb['source_timestamp_raw']+delta, 10.01)
        rgb.update(width=848, height=480, color_format='RGB')
        depth.update(width=848, height=480, color_format='RS2_FORMAT_Z16')
        return rgb, depth

    def test_explicit_wrist_contract_accepts_sensor_skew_but_not_a_different_frame(self):
        rgb, depth = self.wrist_rows()
        history = {'hand_left': [rgb], 'hand_left_depth': [depth]}
        self.assertIsNone(matched_rgbd(history, 'hand_left', 'hand_left_depth', 10.1))
        self.assertEqual(matched_rgbd(history, 'hand_left', 'hand_left_depth', 10.1,
                                     policy=self.wrist_policy()), (rgb, depth))
        for delta in (33_000_000, 66_000_000, -1_000_001):
            rgb, depth = self.wrist_rows(delta)
            self.assertIsNone(matched_rgbd({'hand_left': [rgb], 'hand_left_depth': [depth]},
                                           'hand_left', 'hand_left_depth', 10.1, policy=self.wrist_policy()))

    def test_wrist_contract_rejects_wrong_sequence_profile_format_age_and_ambiguity(self):
        import copy
        for change in (lambda d: d.update(packet_identity=(41, d['packet_identity'][1], d['source_timestamp_raw'])),
                       lambda d: d.update(width=424), lambda d: d.update(color_format='RGB'),
                       lambda d: d.update(received_monotonic_s=9.),
                       lambda d: d.update(received_monotonic_s=10.09)):
            rgb, depth = self.wrist_rows(); change(depth)
            self.assertIsNone(matched_rgbd({'hand_left': [rgb], 'hand_left_depth': [depth]},
                                           'hand_left', 'hand_left_depth', 10.1, policy=self.wrist_policy()))
        rgb, depth = self.wrist_rows()
        other = copy.deepcopy(depth)
        other['source_timestamp_raw'] += 100
        other['packet_identity'] = (40, other['packet_identity'][1]+100, other['source_timestamp_raw'])
        self.assertIsNone(matched_rgbd({'hand_left': [rgb], 'hand_left_depth': [depth, other]},
                                       'hand_left', 'hand_left_depth', 10.1, policy=self.wrist_policy()))
        with self.assertRaises(ValueError):
            matched_rgbd({}, 'hand_right', 'hand_right_depth', 10.1, policy=self.wrist_policy())

    def test_wrist_contract_requires_evidence_ns_and_bounded_tolerance(self):
        from dataclasses import asdict
        row = asdict(self.wrist_policy())
        for change in ({'evidence': ''}, {'source_clock_unit': 'ms'}, {'max_source_gap_ns': 1_000_001},
                       {'max_source_gap_ns': True}, {'publisher_sha256': 'unknown'}):
            with self.assertRaises(ValueError):
                SourcePairingPolicy(**dict(row, **change))
        row.pop('camera')
        with self.assertRaises(ValueError):
            configured_pairing_policies({'rgbd_pairing': {'hand_left': row},
                                         'camera_topics': {'hand_left': '/camera/hand_right_color'}})

    def test_wrist_pairing_status_does_not_claim_metric_calibration(self):
        rgb, depth = self.wrist_rows()
        result = stream_status({'hand_left': [rgb], 'hand_left_depth': [depth]}, 10.1,
                                pairing_policies={'hand_left': self.wrist_policy()})['hand_left']
        self.assertTrue(result['paired'])
        self.assertEqual(result['pairing']['source_gap_ns'], -303872)
        self.assertFalse(result['pairing']['exposure_clock_synchronized_to_robot'])
        self.assertFalse(result['depth_scale_verified'])
        self.assertFalse(result['spatial_registration_verified'])

    def test_pair_requires_source_and_sequence_and_freshness(self):
        color = self.row(7, 1000, 10)
        for depth in (self.row(8, 1000, 10), self.row(7, 1001, 10), self.row(7, 1000, 9)):
            self.assertIsNone(matched_rgbd({"rgb": [color], "depth": [depth]}, "rgb", "depth", 10.1))
        depth = self.row(7, 1000, 10.02)
        self.assertEqual(matched_rgbd({"rgb": [color], "depth": [depth]}, "rgb", "depth", 10.1), (color, depth))
        self.assertIsNone(matched_rgbd({}, "rgb", "depth", 10.1))

    def test_slow_proof_lift_accumulates_with_fresh_following_frames(self):
        now = [10.]
        detector = ResultDetectors(EvidenceStore(lambda: now[0]))
        for i in range(36):
            now[0] += .2
            z = .3 + i * .001
            detector.add_track(ObjectTrack("bread", (0., 0., z), ((-.02, -.02, z-.02), (.02, .02, z+.02)),
                                            (0., 0., z+.05), True, now[0], i, "cal", "test"))
            result = detector.grasp("bread")
            if i < 20:
                self.assertIsNot(result, True)
        self.assertIs(result, True)
        now[0] += .7
        detector.add_track(ObjectTrack("bread", (0., 0., .335), ((-.02, -.02, .315), (.02, .02, .355)),
                                       (0., 0., .385), True, now[0], 36, "cal", "test"))
        self.assertIsNot(detector.grasp("bread"), True)

    def test_pair_rejects_excessive_receipt_delay_despite_matching_identity(self):
        self.assertIsNone(matched_rgbd({'head': [self.row(7, 1000, 10)],
            'head_depth': [self.row(7, 1000, 10.1)]}, 'head', 'head_depth', 10.2))

    def test_native_rgbd_artifacts_preserve_raw_depth_and_do_not_claim_calibration(self):
        rgb = self.row(7, 1000, 10.1)
        rgb.update(width=12, height=8, encoding='UNCOMPRESSED', color_format='RGB',
                   frame_count=2, payload=np.zeros((8, 12, 3), np.uint8).tobytes())
        raw = np.arange(96, dtype='<u2').reshape(8, 12)
        depth = self.row(7, 1000, 10.12)
        depth.update(width=12, height=8, encoding='UNCOMPRESSED', color_format='RS2_FORMAT_Z16',
                     frame_count=2, payload=raw.tobytes())
        history = {'head': [rgb], 'head_depth': [depth]}
        backend = G1Backend.__new__(G1Backend)
        backend.cache = SimpleNamespace(clock=lambda: 10.15)
        backend.transport = SimpleNamespace(camera_frame_history=lambda: history)
        with tempfile.TemporaryDirectory() as d:
            packet = backend.save_rgbd_frame('head', d)
            raw_packet = backend.save_rgbd_frame('head', d, include_preview=False)
            np.testing.assert_array_equal(np.load(raw_packet['depth_artifact']), np.load(packet['depth_artifact']))
            self.assertEqual(raw_packet['view_artifact'], raw_packet['rgb_artifact'])
            self.assertEqual(raw_packet['rgb']['packet_identity'], packet['rgb']['packet_identity'])
            self.assertFalse(raw_packet['depth_scale_verified'])
            np.testing.assert_array_equal(np.load(packet['depth_artifact']), raw)
            self.assertTrue(Path(packet['rgb_artifact']).exists())
            self.assertIsNone(packet['depth_scale_m'])
            self.assertFalse(packet['rgb_depth_registered'])
            self.assertTrue(packet['source_pair_verified'])
        status = stream_status(history, 10.15)
        self.assertTrue(status['head']['paired'])
        self.assertFalse(status['hand_left']['depth']['received'])


if __name__ == "__main__":
    unittest.main()
