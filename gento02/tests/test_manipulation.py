"""Measurements retain their physical scope and reject unusable RGB-D evidence."""
import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT.parent / 'src')]
from gento_agent.manipulation import geometry_status, gripper_measurement, localize_pixel
from gento_agent.bridge import preview_geometry
from gento_agent.control import ControlError
from gento_agent.backend import GentoBackend
from gpt_g1.agent_contracts import AgentError


class MeasurementTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'depth.npy'
        self.depth = np.ones((5, 5), dtype=np.float32)
        k = dict(width=5, height=5, fx=2., fy=2., cx=2., cy=2., coeffs=[0.] * 5, distortion_model=2)
        self.meta = dict(serial='261922074849', color_intrinsics=k, aligned_depth_intrinsics=copy.deepcopy(k),
                         pair_delta_ms=1., age_upper_bound_s_at_return=1., color_timestamp_ms=100.,
                         depth_timestamp_ms=101., depth_artifact=str(self.path))
        self.write_depth()

    def write_depth(self):
        np.save(self.path, self.depth)
        self.meta['file_sha256'] = {self.path.name: hashlib.sha256(self.path.read_bytes()).hexdigest()}

    def localize(self, pixel=None, **kwargs):
        return localize_pixel(self.meta, [2, 2] if pixel is None else pixel,
            capture_monotonic=10., now=11., deproject=lambda value: {
                'position_m': [(value['pixel'][0] - 2) / 2 * value['depth_m'],
                               (value['pixel'][1] - 2) / 2 * value['depth_m'], value['depth_m']]}, **kwargs)

    def test_camera_point_is_never_a_robot_target(self):
        result = self.localize([3, 2])
        self.assertEqual(result['position_m'], [.5, 0., 1.])
        self.assertEqual(result['coordinate_frame'], '261922074849_color_optical')
        self.assertIsNone(result['base_position_m'])
        self.assertFalse(result['suitable_for_robot_motion'])

    def test_stale_depth_rejected_before_sdk(self):
        sdk = Mock()
        with self.assertRaises(AgentError) as caught:
            localize_pixel(self.meta, [2, 2], capture_monotonic=10, now=20, deproject=sdk)
        self.assertEqual(caught.exception.code, 'stale_rgbd')
        sdk.assert_not_called()

    def test_invalid_pixels_rejected(self):
        for pixel in ([5, 2], [-1, 2], [True, 2], [2.0, 2], [2]):
            with self.subTest(pixel=pixel), self.assertRaises(AgentError):
                self.localize(pixel)

    def test_depth_edge_and_hole_rejected(self):
        for value, code in [(float('nan'), 'missing_depth'), (0., 'missing_depth'), (2., 'depth_discontinuity')]:
            self.depth[2, 2] = value
            self.write_depth()
            with self.subTest(value=value), self.assertRaises(AgentError) as caught:
                self.localize()
            self.assertEqual(caught.exception.code, code)

    def test_artifact_tampering_and_profile_mismatch_rejected(self):
        self.path.write_bytes(b'changed')
        with self.assertRaises(AgentError) as caught:
            self.localize()
        self.assertEqual(caught.exception.code, 'artifact_changed')
        self.write_depth()
        self.meta['aligned_depth_intrinsics']['fx'] = 3.
        with self.assertRaises(AgentError) as caught:
            self.localize()
        self.assertEqual(caught.exception.code, 'rgbd_profile')

    def test_real_timeout_is_not_promoted_to_contact(self):
        state = json.loads((ROOT / 'observations/live_agent_gripper_20261112/final_state.json').read_text())['state']
        result = gripper_measurement(state, 'left', 0.2713651835918427)
        self.assertGreater(result['motor_error_rad'], .05)
        self.assertFalse(result['within_motor_tolerance'])
        self.assertTrue(result['low_speed_at_sample'])
        self.assertFalse(result['contact_verified'])
        self.assertFalse(result['physical_closed_verified'])
        self.assertIsNone(result['width_m'])
        self.assertIsNone(result['task_stop_confirmed'])

    def test_missing_geometry_and_capture_cannot_be_invented(self):
        self.assertFalse(geometry_status()['visual_manipulation_ready'])
        backend = GentoBackend(Mock(can_command=False))
        with self.assertRaises(AgentError) as caught:
            backend.localize_rgbd_pixel('arbitrary_path', [1, 2])
        self.assertEqual(caught.exception.code, 'unknown_capture')

    def test_geometry_route_cannot_dispatch_commands_and_rejects_old_boot(self):
        with patch('subprocess.run') as run:
            with self.assertRaises(ControlError):
                preview_geometry({'boot_id': 'old'}, 'new')
            run.assert_not_called()
            run.return_value = Mock(stdout='{"hardware_execution_ready":false}', returncode=0, stderr='')
            result = preview_geometry({'boot_id': 'new', 'side': 'left'}, 'new')
            self.assertFalse(result['hardware_execution_ready'])
            self.assertEqual(run.call_args.args[0][-1], 'gento_agent.geometry_worker')
            self.assertEqual(run.call_args.kwargs['timeout'], 15)


if __name__ == '__main__':
    unittest.main()
