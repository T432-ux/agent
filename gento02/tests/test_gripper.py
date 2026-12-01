"""Bounded gripper execution and conflict/fault/watchdog behavior."""
import time
import unittest

from test_control_chain import FakeIO, BridgeCore, MAPPING
from gento_agent.control import ControlError
from gento_agent.gripper import SettlingWindow, validate_gripper_steps


class GripperTests(unittest.TestCase):
    def setUp(self):
        self.io = FakeIO()
        self.io.state['input_mode'] = 0
        self.core = BridgeCore(self.io, MAPPING)

    def tearDown(self):
        self.core.close()

    def request(self, value=.95, duration=2.):
        return dict(boot_id=self.core.boot_id, request_id='grip', initial=self.io.state['positions'],
            steps=[{'side': 'left', 'target_normalized': value, 'duration_s': duration}],
            allowed_parts=['left_gripper'])

    def wait(self, *, heartbeat=True):
        end = time.monotonic()+7
        while time.monotonic() < end:
            v = self.core.task(self.request()) if heartbeat else self.core._task('grip')
            if v['status'] in ('completed', 'failed', 'cancelled'):
                return v
            time.sleep(.02)
        self.fail('No terminal gripper task')

    def test_measured_goal_without_arm_commands(self):
        self.core.execute(self.request())
        result = self.wait()
        self.assertEqual(result['status'], 'completed')
        self.assertTrue(result['stop']['stop_confirmed'])
        self.assertAlmostEqual(result['goal_evidence'][0]['feedback']['raw'][0], .08)
        self.assertEqual(self.io.published, [])
        self.assertEqual(self.io.selected, [])

    def test_limits_and_fault_gate_before_commands(self):
        for request in [self.request(.5), self.request(.95,.5), self.request(float('nan'))]:
            with self.assertRaises(ControlError):
                self.core.execute(request)
        self.io.state['gripper_feedback']['left']['error'] = [8]
        with self.assertRaises(ControlError):
            self.core.execute(self.request())
        self.assertEqual(self.io.gripper_commands, [])
        self.io.state['gripper_feedback']['left']['error'] = [0]
        with self.assertRaises(ControlError) as caught:
            self.core.execute(self.request())
        self.assertEqual(caught.exception.code, 'gripper_disabled')

    def test_external_publisher_interrupts_without_competing_hold(self):
        self.core.execute(self.request())
        time.sleep(.1)
        self.io.state['gripper_external_sequence'] += 1
        result = self.wait()
        self.assertEqual(result['error']['code'], 'gripper_owner_conflict')
        self.assertFalse(result['stop']['stop_confirmed'])
        count = len(self.io.gripper_commands)
        time.sleep(.1)
        self.assertEqual(count, len(self.io.gripper_commands))

    def test_client_loss_holds_last_target(self):
        self.core.watchdog_s = .15
        self.core.execute(self.request())
        result = self.wait(heartbeat=False)
        self.assertEqual(result['error']['code'], 'client_watchdog')
        self.assertTrue(result['stop']['stop_confirmed'])
        self.assertLess(self.io.state['gripper_feedback']['left']['raw'][0], .08)

    def test_no_tracking_does_not_claim_arrival(self):
        self.io.track = False
        self.core.execute(self.request())
        result = self.wait()
        self.assertEqual(result['error']['code'], 'gripper_goal_timeout')
        self.assertFalse(result['task_verified'])
        self.assertTrue(result['stop']['stop_confirmed'])
        self.assertFalse(result['stop']['target_arrival_required'])

    def test_settled_response_does_not_claim_motion_target_or_contact(self):
        self.io.track = False
        request = self.request()
        request['steps'][0]['completion'] = 'settled'
        self.core.execute(request)
        result = self.wait()
        self.assertEqual(result['status'], 'completed')
        self.assertTrue(result['stop']['stop_confirmed'])
        evidence = result['goal_evidence'][0]
        self.assertTrue(evidence['feedback_settled'])
        self.assertFalse(evidence['response_changed'])
        self.assertFalse(evidence['target_position_verified'])
        self.assertFalse(evidence['motor_goal_within_tolerance'])
        self.assertFalse(evidence['contact_verified'])
        self.assertGreaterEqual(evidence['settling']['distinct_feedback_samples'], 3)

    def test_cached_feedback_cannot_verify_response_or_stop(self):
        self.io.read()
        self.io.gripper_updates = False
        request = self.request(duration=1.5)
        request['steps'][0]['completion'] = 'settled'
        self.core.execute(request)
        result = self.wait()
        self.assertEqual(result['error']['code'], 'gripper_response_timeout')
        self.assertFalse(result['task_verified'])
        self.assertFalse(result['stop']['stop_confirmed'])

    def test_near_zero_feedback_offset_does_not_invent_a_response(self):
        self.io.track = False
        self.io.state['gripper_feedback']['left']['raw'][0] = -.006
        request = self.request(value=1., duration=.5)
        request['steps'][0]['completion'] = 'settled'
        self.core.execute(request)
        result = self.wait()
        self.assertEqual(result['status'], 'completed')
        evidence = result['goal_evidence'][0]
        self.assertEqual(evidence['before_motor_rad'], -.006)
        self.assertEqual(evidence['command_start_motor_rad'], 0.)
        self.assertFalse(evidence['response_changed'])

    def test_next_segment_rechecks_actual_position(self):
        self.io.track = False
        request = self.request()
        request['steps'] = [dict(side='left', target_normalized=v, duration_s=2., completion='settled')
                            for v in (.95, .90)]
        self.core.execute(request)
        result = self.wait()
        self.assertEqual(result['steps_completed'], 1)
        self.assertEqual(result['error']['code'], 'gripper_step_limit')
        self.assertTrue(result['stop']['stop_confirmed'])
        self.assertGreaterEqual(min(v for _, v in self.io.gripper_commands), .95)

    def test_position_drift_and_velocity_reset_stationary_window(self):
        window = SettlingWindow(0.)
        for seq in range(1, 20):
            row = dict(feedback_sequence=seq, received_monotonic_s=seq*.1,
                       raw=[seq*.004, 0., 0., 30., 30.])
            self.assertIsNone(window.add(row))
        row['raw'][1] = .04
        row.update(feedback_sequence=20, received_monotonic_s=2.)
        self.assertIsNone(window.add(row))
        self.assertFalse(window.samples)

    def test_step_bound_uses_measured_offset_outside_command_range(self):
        self.io.state['gripper_feedback']['left']['raw'][0] = -.08
        with self.assertRaises(ControlError) as caught:
            validate_gripper_steps(self.request()['steps'], self.io.state, ['left_gripper'])
        self.assertEqual(caught.exception.code, 'gripper_step_limit')


if __name__ == '__main__':
    unittest.main()
