"""Behavior tests for Gento and its use of the existing durable agent runtime."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT.parent / 'src')]

from gento_agent import skill
from gento_agent.backend import GentoBackend
from gento_agent.bridge_core import BridgeCore
from gento_agent.control import ControlError, validate_steps, require_feedback
from gpt_g1.agent_contracts import AgentError
from gpt_g1.agent_runtime import AgentRuntime
from gpt_g1.agent_tool import AgentTools

MAPPING = json.loads((ROOT / 'config/joint_mapping.json').read_text())


class FakeIO:
    def __init__(self):
        self.lock = threading.RLock()
        positions = {j['name']: 0. for j in MAPPING['joints']}
        self.state = dict(positions=positions, velocities=dict.fromkeys(positions, 0.),
            arm_state=[2, 2, 1, 1, 0, 0], input_mode=1, joint_age_s=0., state_age_s=0., input_age_s=0.,
            echo_age_s=0., controller_command=dict(positions), sequence=0)
        self.published, self.selected = [], []
        self.gripper_commands = []
        self.state.update(gripper_external_sequence=0, gripper_external_idle_s=1.,
            gripper_feedback={s: {'raw': [0., 0., 0., 30., 30.], 'error': [1], 'age_s': 0., 'error_age_s': 0.}
                              for s in ('left', 'right')})
        self.track = True
        self.echo = True
        self.gripper_updates = True

    def read(self):
        with self.lock:
            self.state['sequence'] += 1
            if self.gripper_updates:
                for row in self.state['gripper_feedback'].values():
                    row['feedback_sequence'] = row.get('feedback_sequence', 0) + 1
                    row['received_monotonic_s'] = time.monotonic()
            return copy.deepcopy(self.state)

    def preflight(self):
        pass

    def preflight_gripper(self):
        pass

    def publish_gripper(self, side, target):
        with self.lock:
            self.gripper_commands.append((side, target))
            if self.track:
                self.state['gripper_feedback'][side]['raw'][0] = 1.6*(1-target)

    def select_input(self, value):
        with self.lock:
            self.selected.append(value)
            self.state['input_mode'] = value

    def publish(self, target):
        with self.lock:
            self.published.append(dict(target))
            if self.track:
                self.state['positions'].update(target)
            if self.echo:
                self.state['controller_command'].update(target)


class FakeTransport:
    can_command = True

    def __init__(self, core):
        self.core = core

    def snapshot(self):
        return self.core.snapshot()

    def execute(self, rid, steps, parts, initial):
        try:
            return self.core.execute(dict(boot_id=self.core.boot_id, request_id=rid,
                steps=steps, allowed_parts=parts, initial=initial))
        except ControlError as exc:
            raise AgentError(exc.code, str(exc))

    def task(self, rid):
        return self.core.task(dict(boot_id=self.core.boot_id, request_id=rid))

    def stop(self, rid):
        return self.core.stop(dict(boot_id=self.core.boot_id, request_id=rid))


def step(delta=.005, duration=.8):
    return dict(side='left', positions_rad=[delta, 0., 0., 0., 0., 0., 0.], duration_s=duration)


class ControlTests(unittest.TestCase):
    def setUp(self):
        self.io = FakeIO()
        self.core = BridgeCore(self.io, MAPPING)

    def tearDown(self):
        self.core.close()

    def body(self, steps=None, rid='m1'):
        return dict(boot_id=self.core.boot_id, request_id=rid, steps=steps or [step()],
                    allowed_parts=['left_arm'], initial=self.io.read()['positions'])

    def wait_terminal(self, rid='m1', heartbeat=True, timeout=5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            result = self.core.task({'boot_id': self.core.boot_id, 'request_id': rid}) if heartbeat else self.core._task(rid)
            if result['status'] in ('completed', 'failed', 'cancelled'):
                return result
            time.sleep(.03)
        self.fail('No terminal bridge result')

    def test_radians_order_bounds_and_duration(self):
        initial = self.io.read()['positions']
        accepted = validate_steps([step(.05, 3)], MAPPING, initial, ['left_arm'])
        self.assertEqual(accepted[0]['positions_rad'][0], .05)
        for bad in [step(3, 3), step(float('nan')), step(.051, 4), step(.05, .5)]:
            with self.assertRaises(ControlError):
                validate_steps([bad], MAPPING, initial, ['left_arm'])
        with self.assertRaises(ControlError):
            validate_steps([dict(step(), side='right')], MAPPING, initial, ['left_arm'])
        with self.assertRaises(ControlError):
            validate_steps([step(.05, 3), step(.1, 3), step(.15, 3), step(.2, 3)], MAPPING, initial, ['left_arm'])

    def test_fault_stale_and_initial_nan_fail_before_ownership(self):
        for field, value in [('arm_state', [100]*4), ('joint_age_s', .4)]:
            with self.subTest(field=field):
                old = self.io.state[field]
                self.io.state[field] = value
                with self.assertRaises(ControlError):
                    self.core.execute(self.body())
                self.io.state[field] = old
        body = self.body()
        body['initial']['Arm_L1_Joint'] = float('nan')
        with self.assertRaises(ControlError):
            self.core.execute(body)
        self.assertEqual(self.io.published, [])
        self.assertEqual(self.io.selected, [])

    def test_completion_requires_measured_goal_echo_and_idle(self):
        self.core.execute(self.body())
        result = self.wait_terminal()
        self.assertEqual(result['status'], 'completed')
        self.assertTrue(result['task_verified'])
        self.assertTrue(result['stop']['stop_confirmed'])
        self.assertEqual(self.io.selected, [3, 0])
        self.assertAlmostEqual(self.io.published[-1]['Arm_L1_Joint'], .005)
        self.assertEqual(self.io.published[-1]['Arm_R1_Joint'], 0.)

    def test_published_commands_do_not_prove_tracking(self):
        self.io.track = False
        self.core.execute(self.body([step(.03, 2)]))
        result = self.wait_terminal(timeout=7)
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['error']['code'], 'goal_timeout')
        self.assertFalse(result['task_verified'])
        self.assertFalse(result['stop']['stop_confirmed'])

    def test_command_echo_required(self):
        self.io.echo = False
        self.core.execute(self.body())
        result = self.wait_terminal(timeout=5)
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['error']['code'], 'goal_timeout')

    def test_disconnect_watchdog_stops_and_releases(self):
        self.core.watchdog_s = .12
        self.core.execute(self.body([step(.02, 2)]))
        result = self.wait_terminal(heartbeat=False)
        self.assertEqual(result['error']['code'], 'client_watchdog')
        self.assertTrue(result['stop']['stop_confirmed'])
        self.assertLess(self.io.published[-1]['Arm_L1_Joint'], .02)

    def test_cancel_and_source_loss(self):
        body = self.body([step(.02, 2)])
        self.core.execute(body)
        time.sleep(.05)
        self.core.stop(body)
        result = self.wait_terminal()
        self.assertEqual(result['status'], 'cancelled')
        self.assertTrue(result['stop']['stop_confirmed'])
        self.core.execute(self.body([step(.02, 2)], 'm2'))
        time.sleep(.05)
        self.io.state['input_mode'] = 1
        result = self.wait_terminal('m2')
        self.assertEqual(result['error']['code'], 'ownership_lost')
        self.assertFalse(result['stop']['stop_confirmed'])
        self.assertEqual(self.io.state['input_mode'], 1)

    def test_duplicate_boot_binding_and_single_owner(self):
        body = self.body([step(.02, 2)])
        self.core.execute(body)
        self.assertEqual(self.core.execute(body)['request_id'], 'm1')
        changed = copy.deepcopy(body)
        changed['steps'] = [step()]
        with self.assertRaises(ControlError):
            self.core.execute(changed)
        with self.assertRaises(ControlError):
            self.core.execute(self.body(rid='other'))
        with self.assertRaises(ControlError):
            self.core.execute(dict(body, boot_id='other'))
        self.core.stop(body)
        self.wait_terminal()

    def test_stale_feedback_during_motion_cannot_claim_stop(self):
        self.core.execute(self.body([step(.02, 2)]))
        time.sleep(.05)
        self.io.state['joint_age_s'] = 1.
        result = self.wait_terminal()
        self.assertEqual(result['error']['code'], 'stale_feedback')
        self.assertFalse(result['stop']['stop_confirmed'])

    def test_same_agent_tools_persistence_and_idempotency(self):
        backend = GentoBackend(FakeTransport(self.core))
        backend.execution_scope = 'fake_transport'
        with tempfile.TemporaryDirectory() as folder:
            with AgentRuntime(folder, backend, skill_engine=skill) as runtime:
                tools = AgentTools(runtime)
                observation = tools.dispatch('observe_scene', {})['result']
                payload = dict(skill_id=skill.SKILL_IDS[0], observation_id=observation['observation_id'],
                               steps=[step()], constraints={'allowed_parts': ['left_arm']})
                plan = tools.dispatch('prepare_skill', payload)['result']
                request = dict(plan_id=plan['plan_id'], request_id='test1')
                task = tools.dispatch('start_skill', request)['result']
                duplicate = tools.dispatch('start_skill', request)['result']
                self.assertEqual(task['execution_id'], duplicate['execution_id'])
                deadline = time.monotonic() + 4
                while runtime.get_task_status(task['execution_id'])['status'] not in ('completed', 'failed'):
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(.05)
                episode = runtime.export_episode(task['execution_id'])
                self.assertEqual(episode['outcome'], 'completed')
                self.assertEqual(episode['schema_version'], 'gento-actuator-episode-v1')
                self.assertFalse(episode['task']['object_task_success'])
                self.assertEqual(len(self.core.tasks), 1)
            backend = GentoBackend(FakeTransport(self.core))
            with AgentRuntime(folder, backend, skill_engine=skill) as restarted:
                previous = restarted.start_skill(plan['plan_id'], 'test1')
                self.assertEqual(previous['execution_id'], task['execution_id'])
                self.assertEqual(len(self.core.tasks), 1)

    def test_readonly_runtime_rejects_start(self):
        transport = FakeTransport(self.core)
        transport.can_command = False
        with tempfile.TemporaryDirectory() as folder, AgentRuntime(folder, GentoBackend(transport), skill_engine=skill) as runtime:
            obs = runtime.observe_scene()
            plan = runtime.prepare_skill(dict(skill_id=skill.SKILL_IDS[0], observation_id=obs['observation_id'],
                steps=[step()], constraints={'allowed_parts': ['left_arm']}))
            with self.assertRaises(AgentError) as caught:
                runtime.start_skill(plan['plan_id'], 'test1')
            self.assertEqual(caught.exception.code, 'read_only')
            self.assertFalse(self.core.tasks)


if __name__ == '__main__':
    unittest.main()
