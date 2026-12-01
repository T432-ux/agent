import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from gpt_g1.desk_marker_rgbd import (inspect_marker_rgbd, measure_marker_rgbd,
                                    bounded_alignment_error, calibrated_camera, fit_current_table)
from gpt_g1.desk_marker_agent import AgentMarkerSession
from gpt_g1.desk_marker import ROOT, read
from gpt_g1.desk_marker_scene import SceneMarkerPlanner


ROI = [315, 380, 455, 430]


class MarkerRGBDTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        rgb = np.full((800, 1280, 3), 220, np.uint8)
        rgb[525:545, 432:598] = 45
        self.rgb = rgb
        self.depth = np.full((800, 1280), 600, np.uint16)
        self.depth[525:545, 432:598] = 590
        Image.fromarray(rgb).save(self.root/'rgb.png')
        np.save(self.root/'depth.npy', self.depth)
        self.packet = {'camera': 'head', 'source_pair_verified': True,
                       'rgb_artifact': str(self.root/'rgb.png'), 'depth_artifact': str(self.root/'depth.npy'),
                       'captured_monotonic_s': 10.}
        t = np.diag([1., -1., -1., 1.]); t[2, 3] = 1.2
        self.profile = {'fixed_external_camera': True,
            'verification': {key: 'synthetic fixture, not hardware evidence' for key in
                             ('depth_scale', 'rgb_depth_registration', 'camera_to_robot')},
            'camera_geometry': {'width': 1280, 'height': 800,
                'matrix': [[650., 0., 640.], [0., 650., 400.], [0., 0., 1.]],
                'distortion': [], 'base_from_camera': t.tolist(), 'depth_scale_m': .001,
                'calibration_id': 'synthetic', 'validated_for_device': True, 'rgb_depth_registered': True}}

    def test_raw_inspection_does_not_claim_metric_or_registration(self):
        quality, mask, depth, _ = inspect_marker_rgbd(self.packet, ROI)
        self.assertFalse(quality['metric_position_available'])
        self.assertFalse(quality['spatial_registration_verified'])
        self.assertEqual(quality['raw_percentiles'][1], 590)
        self.assertGreater(quality['longitudinal_coverage'], .9)
        np.testing.assert_array_equal(depth, self.depth)
        self.assertGreater(mask.sum(), 1000)

    def test_live_depth_change_changes_geometry_and_current_table_is_fitted(self):
        first = measure_marker_rgbd(self.packet, ROI, self.profile, now_s=10.05)
        self.depth[525:545, 432:598] = 580
        np.save(self.root/'depth.npy', self.depth)
        second = measure_marker_rgbd(self.packet, ROI, self.profile, now_s=10.05)
        self.assertAlmostEqual(second['observed_surface_center_m'][2]-first['observed_surface_center_m'][2], .01)
        self.assertAlmostEqual(first['table_plane_z_ax_by_c'][2], .6, places=5)
        self.assertFalse(first['uses_archived_table_plane'])
        self.assertGreater(abs(first['object_axis_m'][0]), .99)

    def test_missing_scale_and_unregistered_stream_never_produce_metric_target(self):
        with self.assertRaisesRegex(ValueError, 'calibration missing'):
            measure_marker_rgbd(self.packet, ROI, None, now_s=10.05)
        self.profile['camera_geometry']['rgb_depth_registered'] = False
        with self.assertRaisesRegex(ValueError, 'not validated'):
            measure_marker_rgbd(self.packet, ROI, self.profile, now_s=10.05)

    def test_holes_are_not_filled_with_table_depth(self):
        self.depth[525:545, 432:598] = 0
        np.save(self.root/'depth.npy', self.depth)
        quality, *_ = inspect_marker_rgbd(self.packet, ROI)
        self.assertEqual(quality['valid_depth_pixels'], 0)
        with self.assertRaisesRegex(ValueError, 'coverage'):
            measure_marker_rgbd(self.packet, ROI, self.profile, now_s=10.05)

    def test_underexposed_white_table_retains_spatial_support(self):
        self.rgb[self.rgb == 220] = 138
        # An isolated bright patch must not become the entire table estimate.
        self.rgb[505:510,450:455] = 235
        Image.fromarray(self.rgb).save(self.root/'rgb.png')
        result = measure_marker_rgbd(self.packet, ROI, self.profile, now_s=10.05)
        self.assertGreater(result['table_quality']['samples'], 1000)
        self.assertAlmostEqual(result['table_plane_z_ax_by_c'][2], .6, places=5)

    def test_table_plane_rejects_thin_strip_even_with_small_residual(self):
        rng = np.random.default_rng(17)
        points = np.c_[rng.uniform(-.1,.1,1000), rng.uniform(-.0001,.0001,1000),
                       rng.normal(.6,.00001,1000)]
        with self.assertRaisesRegex(ValueError, 'two-dimensional support'):
            fit_current_table(points)

    def test_depth_on_only_one_end_does_not_shift_target_to_that_end(self):
        self.depth[525:545, 432:520] = 0
        np.save(self.root/'depth.npy', self.depth)
        quality, *_ = inspect_marker_rgbd(self.packet, ROI)
        self.assertLess(quality['longitudinal_coverage'], .8)
        with self.assertRaisesRegex(ValueError, 'coverage'):
            measure_marker_rgbd(self.packet, ROI, self.profile, now_s=10.05)

    def test_stale_pair_and_unidentified_mount_are_rejected(self):
        with self.assertRaisesRegex(ValueError, 'expired'):
            measure_marker_rgbd(self.packet, ROI, self.profile, now_s=10.5)
        self.profile['fixed_external_camera'] = False
        with self.assertRaisesRegex(ValueError, 'camera mount'):
            calibrated_camera(self.profile)

    def test_alignment_is_bounded_xy_and_retains_height_error_without_descending(self):
        surface = {'source': 'current_rgbd', 'metric_position_available': True,
                   'observed_surface_center_m': [.03, .04, -.1], 'captured_monotonic_s': 10.}
        proposal = bounded_alignment_error(surface, np.eye(4), np.eye(4), [0, 0, .01], now_s=10.1)
        np.testing.assert_allclose(proposal['proposed_delta_xyz_m'], [.003, .004, 0.])
        self.assertAlmostEqual(proposal['position_error_m'][2], -.09)
        self.assertFalse(proposal['motion_executed'])
        with self.assertRaisesRegex(ValueError, 'stale'):
            bounded_alignment_error(surface, np.eye(4), np.eye(4), [0, 0, 0], now_s=11.)

    def test_missing_calibration_returns_to_agent_without_legacy_plan_or_motion(self):
        session = AgentMarkerSession.__new__(AgentMarkerSession)
        session.phase = 'initial'; session.replans = []; session.planner = None
        session.rgbd_enabled = True; session.rgbd_profile = None; session.run = self.root
        scene = read(ROOT/'data/20261105_135358_subtask_01_marker_agent_7f93c5/execution/initial.json')
        session.initial = scene; session.snapshot = lambda name: copy.deepcopy(scene)
        def call(tool, args=None):
            if tool == 'rgbd_status': return {'head': {'paired': True}}
            if tool == 'get_rgbd_frame': return self.packet
            if tool == 'observe_scene': return scene['observation']
            self.fail('Unexpected action: '+tool)
        session.call = call
        with patch('gpt_g1.desk_marker_agent.time.monotonic', return_value=10.05), \
             patch('gpt_g1.desk_marker_agent.SceneMarkerPlanner') as old_planner:
            self.assertFalse(session.prepare_current(ROI))
            old_planner.assert_not_called()
        self.assertEqual(session.phase, 'needs_replan')
        self.assertTrue((self.root/'rgbd_quality.json').exists())

    def test_scene_target_uses_measured_geometry_and_verified_tool_offset(self):
        scene = read(ROOT/'data/20261105_135358_subtask_01_marker_agent_7f93c5/execution/initial.json')
        roi = [320, 385, 455, 430]
        legacy = SceneMarkerPlanner(scene['observation'], scene['images']['head'], roi=roi)
        contact = np.eye(4); contact[:3, 3] = legacy.contact_local
        metric = {'metric_position_available': True, 'marker': legacy.report['marker_current'],
                  'observed_surface_center_m': (legacy.new_center+[.008, -.006, .012]).tolist(),
                  'object_axis_m': [0., 1., 0.], 'table_plane_z_ax_by_c': legacy.plane.tolist()}
        tool = {'tool_calibration': {'validated_for_device': True, 'evidence': 'synthetic',
                'link_to_contact': contact.tolist(), 'surface_to_contact_m': [0., 0., -.012]}}
        current = SceneMarkerPlanner(scene['observation'], scene['images']['head'], roi=roi,
                                     rgbd_geometry=metric, rgbd_profile=tool)
        np.testing.assert_allclose(current.new_center, legacy.new_center+[.008, -.006, 0.])
        self.assertTrue(current.report['uses_current_depth'])
        with self.assertRaisesRegex(ValueError, 'wrist-to-contact'):
            SceneMarkerPlanner(scene['observation'], scene['images']['head'], roi=roi, rgbd_geometry=metric)


if __name__ == '__main__':
    unittest.main()
