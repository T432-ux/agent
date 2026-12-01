"""Recorded-scene checks and workflow rejection tests; never connect to hardware."""
import json
from pathlib import Path
import shutil
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

import numpy as np

from gpt_g1.bread_task import ROOT, REFERENCE, Session, depth_point, native_pixels, prepare_paths, prepare_retry_paths, read, save
from gpt_g1.g1_kinematics import G1Kinematics


RECORDED = ROOT / 'runs/left_bread_green_box_20261029_repeat_1127'


class BreadTaskTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.run = Path(directory.name)

    def scene(self):
        for name in ('initial_state.json', 'head_depth.npy'):
            shutil.copy2(RECORDED / name, self.run / name)

    def test_reproduces_executed_paths_and_restores_current_initial(self):
        self.scene()
        plans, geometry = prepare_paths(self.run, [346, 486], [474, 307])
        expected = read(RECORDED / 'approach_grasp_steps.json')['steps']
        for actual, prior in zip(plans['approach_grasp'][1:], expected[1:]):
            np.testing.assert_allclose(actual['waypoints_rad'], prior['waypoints_rad'], atol=1e-10)
        initial = read(self.run / 'initial_state.json')['result']['state']['arms']['message']['position'][:7]
        np.testing.assert_array_equal(plans['return_initial'][0]['waypoints_rad'][-1], initial)
        self.assertEqual(plans['carry_place'], read(RECORDED / 'carry_place_steps.json')['steps'])
        self.assertFalse(geometry['motion_limits_changed'])

    def test_changed_head_rejects_reference_camera_transform(self):
        self.scene()
        initial = read(self.run / 'initial_state.json')
        initial['result']['state']['head']['message']['motor_states'][0]['position'] += .02
        save(self.run / 'initial_state.json', initial)
        with self.assertRaisesRegex(ValueError, 'Head or waist'):
            prepare_paths(self.run, [346, 486], [474, 307])
        self.assertFalse((self.run / 'approach_grasp_steps.json').exists())

    def test_new_bread_position_beyond_historical_radius_gets_a_new_grasp(self):
        self.scene()
        scene = read(REFERENCE / 'scene_points.json')
        old_target = np.array(read(REFERENCE / 'deep_pose.json')['result']['base_from_link'])
        for shift in ([0, .16, 0], [0, .16, .02]):
            with self.subTest(shift=shift):
                bread = np.array(scene['bread_top']['xyz']) + shift
                with patch('gpt_g1.bread_task.depth_point', side_effect=[bread, np.array(scene['box_floor']['xyz'])]):
                    plans, geometry = prepare_paths(self.run, [346, 486], [474, 307])
                target = old_target.copy()
                target[:3, 3] += shift
                np.testing.assert_allclose(geometry['grasp_target'], target, atol=1e-12)
                k = G1Kinematics(ROOT / 'assets/g1/model.urdf')
                positions = k.positions_from_state(read(self.run / 'initial_state.json')['result']['state'])
                qg = plans['approach_grasp'][-1]['waypoints_rad'][-1]
                positions.update(zip(k.names['left'], qg))
                np.testing.assert_allclose(k.forward(positions)['arm_left_link7'], target, atol=1e-3)

    def test_new_bread_position_still_requires_an_ik_solution(self):
        self.scene()
        scene = read(REFERENCE / 'scene_points.json')
        bread = np.array(scene['bread_top']['xyz']) + [1, 0, 0]
        with patch('gpt_g1.bread_task.depth_point', side_effect=[bread, np.array(scene['box_floor']['xyz'])]):
            with self.assertRaisesRegex(ValueError, 'Position/orientation residual'):
                prepare_paths(self.run, [346, 486], [474, 307])
        self.assertFalse((self.run / 'approach_grasp_steps.json').exists())

    def test_changed_box_rejects_reference_placement(self):
        self.scene()
        depth = np.load(self.run / 'head_depth.npy')
        depth[303:312, 470:479] += 100
        np.save(self.run / 'head_depth.npy', depth)
        with self.assertRaisesRegex(ValueError, 'Box has moved'):
            prepare_paths(self.run, [346, 486], [474, 307])

    def test_invalid_or_edge_depth_is_rejected(self):
        intrinsic = {'ppx': 10, 'ppy': 10, 'fx': 100, 'fy': 100}
        for depth in (np.zeros((20, 20)), np.full((20, 20), np.nan)):
            with self.assertRaises(ValueError):
                depth_point(depth, [10, 10], intrinsic, np.eye(4))
        with self.assertRaises(ValueError):
            depth_point(np.ones((20, 20))*1000, [1, 1], intrinsic, np.eye(4))

    def session(self):
        session = Session(Mock(), Mock(), self.run, time.time())
        session.gate.phase = 'held'
        session.plans = {'carry_place': []}
        return session

    def test_no_move_without_visual_review_or_in_wrong_order(self):
        session = self.session()
        session.execute = Mock()
        for command in ({'tool': 'place'}, {'tool': 'place', 'visual_ok': False},
                        {'tool': 'return', 'visual_ok': True}):
            with self.assertRaises(ValueError):
                session.handle(command)
        session.execute.assert_not_called()
        session.client.call.assert_not_called()

    def test_completed_batch_cannot_be_replayed(self):
        session = self.session()
        session.execute = Mock()
        session.checkpoint = lambda phase: setattr(session.gate, 'phase', phase)
        session.handle({'tool': 'place', 'visual_ok': True})
        with self.assertRaises(ValueError):
            session.handle({'tool': 'place', 'visual_ok': True})
        session.execute.assert_called_once_with('carry_place')

    def test_unknown_execution_outcome_prevents_automatic_retry(self):
        session = self.session()
        session.client.call.side_effect = RuntimeError('connection interrupted')
        with self.assertRaisesRegex(RuntimeError, 'connection interrupted'):
            session.handle({'tool': 'place', 'visual_ok': True})
        self.assertEqual(session.gate.phase, 'fault')
        with self.assertRaises(ValueError):
            session.handle({'tool': 'place', 'visual_ok': True})
        self.assertEqual(session.client.call.call_count, 1)

    def test_empty_grasp_retry_requires_negative_visual_assessment(self):
        session = self.session()
        session.execute = Mock()
        session.checkpoint = lambda phase: setattr(session.gate, 'phase', phase)
        with self.assertRaises(ValueError):
            session.handle({'tool': 'retry', 'visual_ok': True})
        with patch('gpt_g1.bread_task.capture_depth', return_value=None) as capture:
            session.handle({'tool': 'retry', 'visual_ok': False})
        session.execute.assert_called_once_with('reopen_clear')
        capture.assert_called_once_with(self.run / 'retry_depth')
        session.toolkit.close.assert_not_called()
        self.assertEqual(session.gate.phase, 'retry_scene')
        with self.assertRaises(ValueError):
            session.handle({'tool': 'place', 'visual_ok': True})

    def test_second_empty_grasp_does_not_start_an_unbounded_retry(self):
        session = self.session()
        session.gate.phase = 'retry_held'
        with self.assertRaises(ValueError):
            session.handle({'tool': 'retry', 'visual_ok': False})
        session.client.call.assert_not_called()

    def retry_scene(self):
        recorded = ROOT / 'runs/left_bread_green_box_20261029_optimized_v1'
        shutil.copy2(recorded / 'initial_state.json', self.run / 'initial_state.json')
        shutil.copy2(recorded / 'retry_state.json', self.run / 'retry_scene_state.json')
        (self.run / 'retry_depth').mkdir()
        shutil.copy2(recorded / 'head_depth.npy', self.run / 'retry_depth/head_depth.npy')
        return read(self.run / 'retry_scene_state.json')['started_unix']

    def test_retry_replays_the_successful_measured_correction(self):
        observed_at = self.retry_scene()
        with patch('gpt_g1.bread_task.time.time', return_value=observed_at + 1):
            steps = prepare_retry_paths(self.run, [307, 503], .008)
        recorded = ROOT / 'runs/left_bread_green_box_20261029_optimized_v1'
        expected = read(recorded / 'retry_geometry.json')['target']
        np.testing.assert_allclose(read(self.run / 'retry_geometry.json')['target'], expected, atol=1e-12)
        self.assertEqual(len(steps), 2)
        with self.assertRaises(ValueError):
            prepare_retry_paths(self.run, [307, 503], .011)

    def test_retry_replans_beyond_the_previous_local_position_bounds(self):
        observed_at = self.retry_scene()
        bread = np.array(read(REFERENCE / 'scene_points.json')['bread_top']['xyz']) + [0, -.12, .02]
        with patch('gpt_g1.bread_task.time.time', return_value=observed_at + 1), \
                patch('gpt_g1.bread_task.depth_point', return_value=bread):
            steps = prepare_retry_paths(self.run, [307, 503], 0)
        target = np.array(read(self.run / 'retry_geometry.json')['target'])
        k = G1Kinematics(ROOT / 'assets/g1/model.urdf')
        positions = k.positions_from_state(read(self.run / 'retry_scene_state.json')['result']['state'])
        current = k.forward(positions)['arm_left_link7']
        self.assertGreater(np.linalg.norm(target[:2, 3] - current[:2, 3]), .08)
        self.assertGreater(target[2, 3], .625)
        positions.update(zip(k.names['left'], steps[-1]['waypoints_rad'][-1]))
        np.testing.assert_allclose(k.forward(positions)['arm_left_link7'], target, atol=1e-3)

    def test_retry_rejects_contact_below_the_table_clearance(self):
        observed_at = self.retry_scene()
        bread = np.array(read(REFERENCE / 'scene_points.json')['bread_top']['xyz']) + [0, 0, -.02]
        with patch('gpt_g1.bread_task.time.time', return_value=observed_at + 1), \
                patch('gpt_g1.bread_task.depth_point', return_value=bread):
            with self.assertRaisesRegex(ValueError, 'Retry descent contact path fails the table clearance'):
                prepare_retry_paths(self.run, [307, 503], 0)
        self.assertFalse((self.run / 'retry_align_descend_steps.json').exists())

    def test_scaled_view_pixels_convert_to_native_depth_coordinates(self):
        from PIL import Image
        image_path = self.run / 'head.png'
        Image.new('RGB', (960, 600)).save(image_path)
        save(self.run / 'initial_head.json', {'result': {
            'view_artifact': str(image_path), 'width': 1280, 'height': 800}})
        self.assertEqual(native_pixels(self.run, 'initial', [225, 354], 'view'), [300, 472])
        self.assertEqual(native_pixels(self.run, 'initial', [300, 472], 'native'), [300, 472])


if __name__ == '__main__':
    unittest.main()
