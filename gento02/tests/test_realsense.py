"""RGB-D source validation, explicit units and camera-disable behavior."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'scripts'), str(ROOT.parent / 'src')]
from capture_realsense import finalize_capture
from gento_agent.backend import GentoBackend
from gpt_g1.agent_contracts import AgentError


class RealSenseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.metadata = {'serial': 'test', 'color_intrinsics': {'width': 2, 'height': 2},
            'raw_depth_intrinsics': {'width': 2, 'height': 2},
            'aligned_depth_intrinsics': {'width': 2, 'height': 2},
            'depth_scale_m_per_unit': .001, 'pair_delta_ms': 3., 'oldest_frame_age_s_at_capture': .02}
        (self.directory / 'color.rgb').write_bytes(bytes(12))
        for name in ['depth_raw.z16', 'depth_aligned.z16']:
            (self.directory / name).write_bytes(np.array([[0, 1000], [2000, 3000]], dtype='<u2').tobytes())
        self.write_metadata()

    def write_metadata(self):
        (self.directory / 'metadata.json').write_text(json.dumps(self.metadata))

    def test_scaled_depth_preserves_invalid_pixels_and_scope(self):
        result = finalize_capture(self.directory, 'test', elapsed_since_capture_start_s=1.)
        actual = np.load(result['depth_artifact'])
        self.assertTrue(np.isnan(actual[0, 0]))
        np.testing.assert_allclose(actual.flat[1:], [1., 2., 3.])
        self.assertFalse(result['camera_to_robot_extrinsics_verified'])
        self.assertFalse(result['metric_accuracy_verified'])
        self.assertEqual(result['finite_depth_fraction'], .75)

    def test_truncated_depth_and_unmatched_profile_rejected(self):
        (self.directory / 'depth_aligned.z16').write_bytes(b'bad')
        with self.assertRaisesRegex(ValueError, 'Truncated'):
            finalize_capture(self.directory, 'test', elapsed_since_capture_start_s=1.)
        self.metadata['aligned_depth_intrinsics']['width'] = 3
        self.write_metadata()
        with self.assertRaisesRegex(ValueError, 'profile'):
            finalize_capture(self.directory, 'test', elapsed_since_capture_start_s=1.)

    def test_stale_or_separated_source_frames_rejected(self):
        with self.assertRaisesRegex(ValueError, 'fresh'):
            finalize_capture(self.directory, 'test', elapsed_since_capture_start_s=9.)
        self.metadata['pair_delta_ms'] = 80
        self.write_metadata()
        with self.assertRaisesRegex(ValueError, 'apart'):
            finalize_capture(self.directory, 'test', elapsed_since_capture_start_s=1.)

    def test_disabled_cameras_and_motion_gate_before_capture(self):
        transport = Mock(can_command=True)
        backend = GentoBackend(transport, cameras=False)
        with patch('subprocess.run') as run:
            for operation in [backend.save_rgbd_frame, backend.save_camera_frame]:
                with self.assertRaises(AgentError) as caught:
                    operation('261922074849', self.directory)
                self.assertEqual(caught.exception.code, 'cameras_disabled')
            run.assert_not_called()
        backend.cameras_enabled = True
        transport.snapshot.return_value = {'active_request': 'motion'}
        with patch('subprocess.run') as run:
            with self.assertRaises(AgentError) as caught:
                backend.save_rgbd_frame('261922074849', self.directory)
            self.assertEqual(caught.exception.code, 'busy')
            run.assert_not_called()


if __name__ == '__main__':
    unittest.main()
