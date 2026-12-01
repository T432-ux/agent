"""Compile recorded paths locally and compare separate versus merged batches."""
import copy
import time
from types import SimpleNamespace
import unittest

import numpy as np

from gpt_g1.desk_marker import ROOT, LIMITS, MarkerPlanner, read
from gpt_g1.desk_timing import summarize_batches
from gpt_g1.g1_backend import G1Observation
from gpt_g1.g1_skill import parse_request, prepare


class TransportTests(unittest.TestCase):
    def test_proof_lift_escapes_contact_without_downward_excursions(self):
        planner = MarkerPlanner.__new__(MarkerPlanner)
        planner.k = SimpleNamespace(limits=lambda side: ([-10.]*7, [10.]*7))
        planner.contact_local = np.zeros(3); planner.pen_axis_local = np.array([1., 0., 0.])
        planner.plane = np.zeros(3)
        def frames(q):
            frame = np.eye(4); frame[2, 3] = q[0]
            return {'arm_left_link7': frame}
        planner.frames = frames
        def curve(height):
            return SimpleNamespace(duration_s=1., waypoints=[[0.]*7, [0.]*7],
                sample=lambda t: [height(t), 0., 0., 0., 0., 0., 0.])
        checks = planner.check(curve(lambda t: .003+.03*t), 'proof_lift', held=True, vertical=np.eye(4))
        self.assertAlmostEqual(checks['minimum_empirical_table_clearance_m'], .003)
        for height in (lambda t: .003+.005*t, lambda t: .006-.004*np.sin(np.pi*t)+.03*max(0., 2*t-1)):
            with self.assertRaises(ValueError):
                planner.check(curve(height), 'proof_lift', held=True, vertical=np.eye(4))

    def test_one_submission_preserves_each_checked_phase_and_derivative_limits(self):
        initial = read(ROOT/'runs/g1_desk_marker_20261104_optimized_01/trial/initial.json')
        held = read(ROOT/'runs/g1_desk_marker_20261104_optimized_01/trial/held.json')
        for scurve in (False, True):
            with self.subTest(scurve=scurve):
                planner = MarkerPlanner(initial['observation'], initial['images']['head'], scurve=scurve)
                planner.plan_carry(planner.refresh(held['observation']['state']))
                original = copy.deepcopy(planner.plans)
                backend = SimpleNamespace(kinematics=planner.k, motion_limits=LIMITS)
                def compile_steps(steps, state, timing):
                    world = G1Observation('obs_fixture', time.monotonic(), state, {}, 'offline_fixture')
                    request = parse_request({'skill_id': 'g1.sequence.left.v1', 'observation_id': world.observation_id,
                        'steps': steps, 'constraints': {'allowed_parts': ['left_arm'], 'trajectory_timing': timing}})
                    return prepare(request, world, 'offline_fixture', backend=backend).actions
                state = copy.deepcopy(held['observation']['state'])
                separate = []
                for name, timing in [('clearance', 'bounded_subdivision'),
                        ('carry', 'scurve' if scurve else 'bounded_subdivision'),
                        ('lower', 'bounded_subdivision' if scurve else 'conservative')]:
                    actions = compile_steps(planner.plans[name]['steps'], state, timing)
                    self.assertAlmostEqual(sum(path.duration_s for _, path in actions), planner.plans[name]['duration_s'], places=7)
                    separate.extend(actions)
                    state['arms']['message']['position'][:7] = list(actions[-1][1].waypoints[-1])
                merged = compile_steps(planner.transport_steps(), held['observation']['state'], 'conservative')
                self.assertEqual(len(separate), len(merged))
                for (_, old), (_, new) in zip(separate, merged):
                    np.testing.assert_allclose(old.waypoints, new.waypoints, atol=0.)
                    self.assertEqual(old.summary(), new.summary())
                self.assertEqual(planner.plans, original)

    def test_timing_uses_runtime_events_and_does_not_invent_model_thinking(self):
        def event(kind, stamp):
            return {'kind': kind, 'monotonic_s': stamp, 'backend_time_s': stamp+1000}
        rows = [
            {'name': 'transport', 'started_unix': 1, 'ended_unix': 10,
             'result': {'status': 'completed', 'routine_model_requests': 0},
             'episode': {'events': [event('command_sent', 2), event('command_returned', 4),
                         event('command_sent', 4.1), event('command_returned', 9), event('completed', 9.2)]}},
            {'name': 'return', 'started_unix': 11, 'ended_unix': 18,
             'result': {'status': 'completed', 'routine_model_requests': 0},
             'episode': {'events': [event('command_sent', 12), event('completed', 17)]}},
        ]
        timing = summarize_batches(rows)
        self.assertEqual(timing['execution_batches'], 2)
        self.assertEqual(timing['batches'][0]['actions_dispatched'], 2)
        self.assertAlmostEqual(timing['batches'][0]['first_command_to_terminal_s'], 7.2)
        self.assertAlmostEqual(timing['batches'][0]['local_action_transition_gaps_s'][0], .1)
        self.assertAlmostEqual(timing['between_batch_gaps_s'][0], 2.8)
        self.assertEqual(timing['local_executor_model_requests'], 0)
        self.assertIsNone(timing['upstream_model_request_count'])
        self.assertIsNone(timing['upstream_model_thinking_s'])


if __name__ == '__main__':
    unittest.main()
