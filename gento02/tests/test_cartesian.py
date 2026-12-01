"""Model offsets compile through the bounded joint executor without camera data."""
import tempfile
import time
import unittest
from unittest.mock import Mock

import numpy as np
from scipy.spatial.transform import Rotation

from test_control_chain import ROOT, MAPPING, FakeIO, FakeTransport, BridgeCore
from gento_agent import skill
from gento_agent.backend import GentoBackend
from gento_agent.kinematics import forward
from gpt_g1.agent_contracts import AgentError
from gpt_g1.agent_runtime import AgentRuntime


class CartesianTests(unittest.TestCase):
    def setUp(self):
        self.io = FakeIO()
        self.core = BridgeCore(self.io, MAPPING)
        self.backend = GentoBackend(FakeTransport(self.core), cameras=False)
        self.world = self.backend.observe()
        self.names = MAPPING['groups']['left_arm']
        self.goal_joints = [self.world.state['positions'][n] for n in self.names]
        self.goal_joints[-1] += .005
        before = forward(ROOT / MAPPING['source_urdf'], self.world.state['positions'], 'left_tool')
        positions = dict(self.world.state['positions'])
        positions.update(zip(self.names, self.goal_joints))
        after = forward(ROOT / MAPPING['source_urdf'], positions, 'left_tool')
        self.offset = dict(side='left', duration_s=.8,
            delta_xyz_m=(np.array(after['position_m']) - before['position_m']).tolist(),
            delta_rpy_rad=(Rotation.from_quat(after['quaternion_xyzw']) *
                           Rotation.from_quat(before['quaternion_xyzw']).inv()).as_euler('xyz').tolist())
        self.solution = dict(ik_converged=True, joint_names=self.names,
            joint_positions_rad=self.goal_joints, collision=dict(sampled_path_clear=True))
        self.backend.solve_tool_pose = Mock(return_value=self.solution)

    def tearDown(self):
        self.core.close()

    def request(self, offset=None):
        return dict(skill_id='gento.cartesian_sequence.v1', observation_id=self.world.observation_id,
            steps=[offset or self.offset], constraints={'allowed_parts': ['left_arm']})

    def plan(self, offset=None):
        return skill.prepare(skill.parse_request(self.request(offset)), self.world, 'session', self.backend)

    def test_offset_rotation_and_independent_fk_without_camera_tcp(self):
        plan = self.plan()
        self.assertEqual(plan.steps[0]['positions_rad'], self.goal_joints)
        self.assertEqual(plan.motion['link'], 'left_tool')
        self.assertFalse(plan.summary()['camera_tcp_calibration_required'])
        self.assertFalse(plan.motion['physical_tcp_verified'])
        self.assertEqual(self.backend.solve_tool_pose.call_args.kwargs['max_joint_delta_rad'], .05)
        self.solution['joint_positions_rad'] = [0.] * 7
        with self.assertRaises(AgentError) as caught:
            self.plan()
        self.assertEqual(caught.exception.code, 'tool_pose_goal_error')

    def test_invalid_offsets_and_model_rejections_never_command(self):
        for change in ({'delta_xyz_m': [.03,.03,0.]}, {'delta_rpy_rad': [0.,0.,float('nan')]},
                       {'side': 'right'}, {'duration_s': .1}):
            with self.subTest(change=change), self.assertRaises(AgentError):
                self.plan(dict(self.offset, **change))
        for change, code in (({'ik_converged': False}, 'ik_not_converged'),
            ({'collision': {'sampled_path_clear': False}}, 'model_collision'),
            ({'joint_positions_rad': [.06] + [0.]*6}, 'step_limit'),
            ({'joint_names': list(reversed(self.names))}, 'model_mismatch')):
            self.backend.solve_tool_pose.return_value = dict(self.solution, **change)
            with self.subTest(code=code), self.assertRaises(AgentError) as caught:
                self.plan()
            self.assertEqual(caught.exception.code, code)
        self.assertEqual(self.io.published, [])

    def test_pose_drift_and_bridge_restart_reject_prepared_offset(self):
        plan = self.plan()
        current = self.backend.observe()
        current.state['positions'][self.names[0]] += .02
        with self.assertRaises(AgentError) as caught:
            skill.validate_start(plan, current, self.backend)
        self.assertEqual(caught.exception.code, 'stale_plan')
        current = self.backend.observe()
        current.state['boot_id'] = 'different'
        with self.assertRaises(AgentError) as caught:
            skill.validate_start(plan, current, self.backend)
        self.assertEqual(caught.exception.code, 'bridge_restarted')

    def test_shared_runtime_executes_and_records_measured_model_pose(self):
        with tempfile.TemporaryDirectory() as folder, AgentRuntime(folder, self.backend, skill_engine=skill) as runtime:
            from gpt_g1.agent_tool import AgentTools
            tools = AgentTools(runtime)
            world = tools.dispatch('observe_scene', {})['result']
            request = self.request()
            request['observation_id'] = world['observation_id']
            plan = tools.dispatch('prepare_skill', request)['result']
            task = tools.dispatch('start_skill', {'plan_id': plan['plan_id'], 'request_id': 'offset'})['result']
            deadline = time.monotonic()+5
            while runtime.get_task_status(task['execution_id'])['status'] not in ('completed', 'failed'):
                self.assertLess(time.monotonic(), deadline)
                time.sleep(.02)
            episode = tools.dispatch('export_episode', {'execution_id': task['execution_id']})['result']
            self.assertEqual(episode['task']['status'], 'completed', episode['task'])
            flags = next(e['data'] for e in episode['events'] if e['kind'] == 'task_verified')
            self.assertTrue(flags['tool_pose_goal_verified'])
            self.assertTrue(flags['joint_goal_verified'])
            self.assertFalse(flags['object_task_success'])
            measured = next(e['data'] for e in episode['events'] if e['kind'] == 'tool_pose_measured')
            self.assertLess(measured['orientation_error_rad'], 1e-6)
            self.assertEqual(self.io.selected, [3, 0])


if __name__ == '__main__':
    unittest.main()
