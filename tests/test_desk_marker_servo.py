"""Synthetic feedback plants only; these tests never connect to the robot."""
import copy
from dataclasses import replace
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

import numpy as np

from gpt_g1.desk_marker_agent import AgentMarkerSession
from gpt_g1.desk_marker_servo import AlignmentLimits, run_alignment, same_target
from gpt_g1.desk_marker_task import MarkerSession, PreMotionReplan


class Plant:
    def __init__(self, error=.012, response=1.):
        self.now = 100.
        self.target = np.array([error, 0., .6])
        self.actual = np.array([0., 0., .68])
        self.response = response
        self.commands = []
        self.frames = 0

    def wait(self, seconds):
        self.now += seconds

    def measure(self):
        self.frames += 1
        error = self.target-self.actual
        return {'geometry': {'metric_position_available': True, 'source': 'current_rgbd',
                    'spatial_registration_verified': True, 'calibration_id': 'synthetic_only',
                    'captured_monotonic_s': self.now,
                    'observed_surface_center_m': self.target.tolist(), 'object_axis_m': [1., 0., 0.]},
                'error': {'position_error_m': error.tolist(), 'horizontal_error_m': float(np.linalg.norm(error[:2]))},
                'frame_identity': [self.frames, self.frames*1000], 'state': {}}

    def execute(self, delta):
        self.commands.append(np.array(delta))
        self.actual += self.response*delta
        self.wait(.2)

    def run(self, **kwargs):
        defaults = {'measure': self.measure, 'prepare': lambda obs, delta: delta,
                    'execute': self.execute, 'clock': lambda: self.now, 'wait': self.wait}
        defaults.update(kwargs)
        return run_alignment(**defaults)


class AlignmentTests(unittest.TestCase):
    def test_measured_error_converges_with_bounded_xy_moves_and_two_frames(self):
        plant = Plant()
        result = plant.run()
        self.assertEqual(result['status'], 'aligned')
        self.assertEqual(result['corrections'], 3)
        np.testing.assert_allclose(plant.commands, [[.005, 0, 0], [.005, 0, 0], [.002, 0, 0]])
        self.assertEqual(plant.frames, 5)
        self.assertAlmostEqual(result['commanded_travel_m'], .012)

    def test_repeated_frame_does_not_supply_second_confirmation(self):
        plant = Plant(error=0.)
        identities = iter([1, 1, 2, 3])
        def measure():
            row = plant.measure(); row['frame_identity'] = [next(identities)]
            return row
        result = plant.run(measure=measure)
        self.assertEqual(result['status'], 'aligned')
        self.assertEqual(plant.frames, 4)
        self.assertEqual(plant.commands, [])

    def test_transient_depth_dropout_resamples_without_moving(self):
        plant = Plant(error=0.)
        calls = 0
        def measure():
            nonlocal calls
            calls += 1
            if calls == 1:
                raise ValueError('Insufficient object depth coverage')
            return plant.measure()
        self.assertEqual(plant.run(measure=measure)['status'], 'aligned')
        self.assertEqual(calls, 3)
        self.assertEqual(plant.commands, [])

    def test_stale_unverified_and_nonfinite_geometry_never_move(self):
        for field, value in [('captured_monotonic_s', 98.), ('metric_position_available', False),
                             ('spatial_registration_verified', False), ('calibration_id', None),
                             ('observed_surface_center_m', [float('nan'), 0, .6])]:
            with self.subTest(field=field):
                plant = Plant()
                def measure():
                    row = plant.measure(); row['geometry'][field] = value
                    return row
                self.assertEqual(plant.run(measure=measure)['status'], 'needs_replan')
                self.assertEqual(plant.commands, [])
                self.assertEqual(plant.frames, 3)

    def test_large_offset_needs_full_replan(self):
        plant = Plant(error=.026)
        self.assertEqual(plant.run()['reason'], 'outside_local_correction_envelope')
        self.assertEqual(plant.commands, [])

    def test_changed_orientation_stops_further_corrections(self):
        plant = Plant()
        def measure():
            row = plant.measure()
            if plant.frames > 1:
                row['geometry']['object_axis_m'] = [0., 1., 0.]
            return row
        self.assertEqual(plant.run(measure=measure)['status'], 'needs_replan')
        self.assertEqual(len(plant.commands), 1)

    def test_wrong_sign_and_stalled_response_stop_without_retrying_path(self):
        for response, reason, count in [(-1., 'correction_diverged', 1), (0., 'correction_did_not_converge', 2)]:
            with self.subTest(response=response):
                plant = Plant(response=response)
                self.assertEqual(plant.run()['reason'], reason)
                self.assertEqual(len(plant.commands), count)

    def test_travel_time_and_planning_freshness_budgets(self):
        plant = Plant(error=.025, response=.5)
        result = plant.run()
        self.assertEqual(result['reason'], 'correction_travel_budget')
        self.assertLessEqual(result['commanded_travel_m'], .025)
        plant = Plant()
        def slow_plan(obs, delta):
            plant.wait(.36)
            return delta
        self.assertEqual(plant.run(prepare=slow_plan)['status'], 'needs_replan')
        self.assertEqual(plant.commands, [])
        plant = Plant()
        def very_slow_plan(obs, delta):
            plant.wait(26.)
            return delta
        self.assertEqual(plant.run(prepare=very_slow_plan)['reason'], 'alignment_time_budget')
        self.assertEqual(plant.commands, [])

    def test_actuator_exception_is_propagated_once(self):
        plant = Plant()
        execute = Mock(side_effect=ValueError('controller collision'))
        with self.assertRaisesRegex(ValueError, 'controller collision'):
            plant.run(execute=execute)
        execute.assert_called_once()
        self.assertEqual(plant.frames, 1)

    def test_unsigned_axis_and_invalid_limits(self):
        geometry = Plant().measure()['geometry']
        same_target(geometry, dict(geometry, object_axis_m=[-1., 0., 0.]))
        for values in [{'maximum_step_m': .006}, {'maximum_target_drift_m': float('nan')},
                       {'maximum_axis_change_deg': 4.}, {'maximum_observations': 2.5},
                       {'maximum_corrections': True}]:
            with self.subTest(values=values), self.assertRaises(ValueError):
                Plant().run(limits=replace(AlignmentLimits(), **values))


class SessionAlignmentTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        session = AgentMarkerSession.__new__(AgentMarkerSession)
        session.run = Path(temp.name); session.phase = 'precontact'
        session.latest = {'ended_unix': time.time()}; session.rows = []; session.alignments = []
        session.planner = Mock(); session.rgbd_profile = None
        self.session = session

    def test_missing_tool_calibration_is_replan_without_fault_or_motion(self):
        self.session.batch = Mock()
        self.assertIsNone(self.session.align_precontact())
        self.assertEqual(self.session.phase, 'needs_replan')
        self.session.batch.assert_not_called()

    def test_failed_alignment_never_reaches_parent_descent(self):
        self.session.align_precontact = Mock(return_value=None)
        with patch.object(MarkerSession, 'handle') as motion:
            self.assertFalse(self.session.handle({'tool': 'grasp', 'visual_ok': True}))
        motion.assert_not_called()
        self.session.planner.retarget_grasp.assert_not_called()

    def test_grasp_uses_aligned_measurement_then_rechecks_after_planning(self):
        row = Plant(error=0.).measure()
        self.session.align_precontact = Mock(return_value=row)
        self.session.measure_alignment = Mock(return_value=copy.deepcopy(row))
        self.session.tool_profile = Mock(return_value={'synthetic': True})
        plan = {'steps': [{'kind': 'joint_path'}]}
        self.session.planner.retarget_grasp.return_value = plan
        self.assertTrue(self.session.prepare_measured_grasp())
        self.session.planner.retarget_grasp.assert_called_once_with(row['geometry'], row['state'], {'synthetic': True})
        self.assertAlmostEqual(plan['steps'][0]['start_not_after_s'], 100.35)
        changed = copy.deepcopy(row); changed['geometry']['observed_surface_center_m'][0] += .002
        self.session.measure_alignment.return_value = changed
        self.assertFalse(self.session.prepare_measured_grasp())
        self.assertEqual(self.session.phase, 'needs_replan')

    def test_rejected_before_actuation_is_replan_but_actuator_failure_is_fault(self):
        self.session.tool_profile = Mock(return_value={})
        with patch('gpt_g1.desk_marker_servo.run_alignment', side_effect=PreMotionReplan('old frame')):
            self.assertIsNone(self.session.align_precontact())
        self.assertEqual(self.session.phase, 'needs_replan')
        self.session.phase = 'precontact'
        with patch('gpt_g1.desk_marker_servo.run_alignment', side_effect=ValueError('controller collision')):
            with self.assertRaisesRegex(ValueError, 'controller collision'):
                self.session.align_precontact()
        self.assertEqual(self.session.phase, 'fault')


if __name__ == '__main__':
    unittest.main()
