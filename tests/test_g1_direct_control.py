"""Direct G1 tools and native-mode startup, using recorded feedback and fake IO."""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from gpt_g1 import agent_cli
from gpt_g1.agent_contracts import AgentError
from gpt_g1.agent_memory import MemoryStore
from gpt_g1.agent_runtime import AgentRuntime
from gpt_g1.agent_tool import AgentTools
from gpt_g1.g1_backend import G1Backend
from gpt_g1.g1_kinematics import G1Kinematics
from gpt_g1.g1_transport import NativeG1Transport
from test_g1_backend import FakeG1, ROOT, arm_positions, run_to_end


class FakeNativeTransport(FakeG1):
    """Native CLI lifecycle with simulated IO; never imports a DDS connection."""
    instances = []

    def __init__(self, config, cache, log_dir, *, commands_enabled=False, initial_state=None):
        super().__init__(initial_state=initial_state)
        self.config = config
        self.cache = cache
        self.cache.clock = lambda: self.now
        self.can_command = commands_enabled
        self.opened = self.closed = self.publishers_prepared = False
        self.advance(.02)
        self.advance(.02)
        self.instances.append(self)

    def open(self, *, cameras=True):
        self.opened = True

    def prepare_commands(self):
        assert self.can_command
        self.publishers_prepared = True

    def motion_resume(self):
        assert self.owner is not None
        self.commands.append(("resume",))
        self.state["motion"]["mode"] = 1

    def camera_frames(self):
        return {}

    def close(self):
        self.closed = True


def serve_fake_native():
    """RPent subprocess tests use synthetic feedback. Recorded-state tests stay separate."""
    from functools import partial
    from g1_simulated_feedback import simulated_feedback
    from gpt_g1.__main__ import main
    synthetic = partial(FakeNativeTransport, initial_state=simulated_feedback())
    with patch("gpt_g1.g1_transport.NativeG1Transport", synthetic):
        raise SystemExit(main())


class DirectControlTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        from gpt_g1.g1_feedback import FeedbackCache
        self.transport = FakeNativeTransport({}, FeedbackCache(), self.directory.name, commands_enabled=True)
        self.backend = G1Backend(self.transport.cache, self.transport,
                                 G1Kinematics(ROOT / "assets/g1/model.urdf"), scope="hardware_control")
        self.runtime = AgentRuntime(self.directory.name, self.backend)
        self.addCleanup(self.runtime.close)
        self.tools = AgentTools(self.runtime)

    def prepare(self, step, side="left"):
        world = self.runtime.observe_scene()
        part = "gripper" if step["kind"] == "gripper" else "arm"
        return self.runtime.prepare_skill({"skill_id": f"g1.sequence.{side}.v1",
            "observation_id": world["observation_id"], "steps": [step],
            "constraints": {"allowed_parts": [f"{side}_{part}"]}})

    def execute(self, step, side="left"):
        plan = self.prepare(step, side)
        return run_to_end(self.runtime, self.runtime.start_skill(plan["plan_id"], plan["plan_id"]))

    def test_cartesian_delta_and_pose_use_link7_without_camera_or_tcp(self):
        before = self.tools.dispatch("get_arm_pose", {"side": "left"})["result"]
        task = self.execute({"kind": "cartesian_delta", "delta_xyz_m": [0, 0, .005]})
        self.assertEqual(task["status"], "completed", task)
        after = self.backend.arm_pose("left")
        np.testing.assert_allclose(np.array(after["base_from_link"])[:3, 3],
                                   np.array(before["base_from_link"])[:3, 3] + [0, 0, .005], atol=.001)
        self.assertEqual(after["controlled_link"], "arm_left_link7")
        self.assertIsNone(self.backend.geometry)
        self.assertIsNone(task["object_task_success"])

    def test_video_trigger_precedes_actuator_commands_and_observation_does_not_trigger(self):
        calls=[]
        class Recorder:
            def begin_action(inner):calls.append(len(self.transport.commands))
        self.backend.video_recorder=Recorder()
        self.runtime.observe_scene()
        self.backend.arm_pose('left')
        self.assertEqual(calls,[])
        task=self.execute({'kind':'gripper','target_normalized':.5,'expected_raw':[43,46]})
        self.assertEqual(task['status'],'completed')
        self.assertEqual(calls,[0])
        command_count=len(self.transport.commands)
        target=list(arm_positions(self.transport.cache.snapshot(),'left'));target[0]+=.01
        task=self.execute({'kind':'joint_path','waypoints_rad':[target]})
        self.assertEqual(task['status'],'completed')
        self.assertEqual(calls,[0,command_count])

    def test_recording_exception_does_not_fail_gripper_or_arm(self):
        class Recorder:
            def begin_action(inner):raise RuntimeError('encoder failed')
            def status(inner):return {'state':'recording','errors':[]}
        self.backend.video_recorder=Recorder()
        task=self.execute({'kind':'gripper','target_normalized':.5,'expected_raw':[43,46]})
        self.assertEqual(task['status'],'completed',task)
        target=list(arm_positions(self.transport.cache.snapshot(),'left'));target[0]+=.01
        task=self.execute({'kind':'joint_path','waypoints_rad':[target]})
        self.assertEqual(task['status'],'completed',task)
        self.assertNotIn('stop',[row[0] for row in self.transport.commands])
        self.assertFalse(self.backend.video_recording_status()['recording_complete'])
        self.assertEqual(self.backend.video_recording_status()['errors'][0]['phase'],'action_trigger')

    def test_unavailable_recording_setup_preserves_action_timing_and_error(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as directory:
            self.backend.kinematics=SimpleNamespace(path=Path(directory)/'assets/g1/model.urdf')
            with patch('gpt_g1.g1_video.ThreeCameraRecorder',side_effect=ValueError('head camera unavailable')):
                status=self.backend.arm_video_recording(Path(directory)/'data/trial','setup_failure')
            self.assertEqual(status['state'],'unavailable')
            self.assertIsNone(status['started_unix_s'])
            task=self.execute({'kind':'gripper','target_normalized':.5,'expected_raw':[43,46]})
            self.assertEqual(task['status'],'completed',task)
            result=self.backend.stop_video_recording()
            self.assertIsNotNone(result['started_unix_s'])
            self.assertFalse(result['recording_complete'])
            self.assertTrue((Path(directory)/'data/trial/recording_failure.json').exists())

    def test_opt_in_retiming_reaches_same_target_without_raising_limits(self):
        target=list(arm_positions(self.transport.cache.snapshot(),'left'))
        target[0]+=.1
        step={'kind':'joint_path','waypoints_rad':[target]}
        old=self.prepare(step)
        world=self.runtime.observe_scene()
        new=self.runtime.prepare_skill({'skill_id':'g1.sequence.left.v1',
            'observation_id':world['observation_id'],'steps':[step],
            'constraints':{'allowed_parts':['left_arm'],'trajectory_timing':'bounded_subdivision'}})
        self.assertLess(new['actions'][0]['path']['duration_s'],old['actions'][0]['path']['duration_s'])
        self.assertEqual(new['actions'][0]['path']['waypoints'],old['actions'][0]['path']['waypoints'])
        self.assertEqual(new['actions'][0]['path']['derivative_limits'],old['actions'][0]['path']['derivative_limits'])
        task=run_to_end(self.runtime,self.runtime.start_skill(new['plan_id'],'retiming_test'))
        self.assertEqual(task['status'],'completed',task)
        np.testing.assert_allclose(arm_positions(self.transport.cache.snapshot(),'left'),target,atol=.005)

    def test_scurve_runtime_reaches_the_checked_endpoint(self):
        target=list(arm_positions(self.transport.cache.snapshot(),'left'));target[0]+=.2
        world=self.runtime.observe_scene()
        plan=self.runtime.prepare_skill({'skill_id':'g1.sequence.left.v1','observation_id':world['observation_id'],
            'steps':[{'kind':'joint_path','waypoints_rad':[target]}],
            'constraints':{'allowed_parts':['left_arm'],'trajectory_timing':'scurve'}})
        self.assertEqual(plan['actions'][0]['path']['profile'],'synchronized_straight_legs_with_bounded_jerk')
        task=run_to_end(self.runtime,self.runtime.start_skill(plan['plan_id'],'scurve_test'))
        self.assertEqual(task['status'],'completed',task)
        np.testing.assert_allclose(arm_positions(self.transport.cache.snapshot(),'left'),target,atol=.005)

    def test_visual_deadline_is_checked_after_video_start_before_any_arm_command(self):
        target = list(arm_positions(self.transport.cache.snapshot(), 'left')); target[0] += .005
        deadline = self.transport.now+.1
        plan = self.prepare({'kind': 'joint_path', 'waypoints_rad': [target], 'start_not_after_s': deadline})
        # Encoder startup can consume the last usable part of an observation.
        with patch.object(self.backend, '_begin_video_action', side_effect=lambda: self.transport.advance(.12)):
            task = run_to_end(self.runtime, self.runtime.start_skill(plan['plan_id'], 'expired_visual'))
        self.assertEqual(task['error']['code'], 'visual_target_expired')
        self.assertEqual(task['command_count'], 0)
        self.assertEqual(self.transport.commands, [])

    def test_valid_visual_deadline_does_not_interrupt_a_started_trajectory(self):
        target = list(arm_positions(self.transport.cache.snapshot(), 'left')); target[0] += .005
        deadline = self.transport.now+.1
        task = self.execute({'kind': 'joint_path', 'waypoints_rad': [target], 'start_not_after_s': deadline})
        self.assertEqual(task['status'], 'completed', task)
        self.assertGreater(self.transport.now, deadline)
        self.assertNotIn('stop', [command[0] for command in self.transport.commands])

    def test_visual_path_binds_measured_joints_and_waist(self):
        target = list(arm_positions(self.transport.cache.snapshot(), 'left')); target[0] += .005
        for part in ('arms', 'waist'):
            with self.subTest(part=part):
                plan = self.prepare({'kind': 'joint_path', 'waypoints_rad': [target],
                                     'start_not_after_s': self.transport.now+.35})
                if part == 'arms':
                    self.transport.state['arms']['position'][0] += .004
                else:
                    self.transport.state['waist']['motor_states'][0]['position'] += .02
                self.transport.advance(.02)
                task = run_to_end(self.runtime, self.runtime.start_skill(plan['plan_id'], 'changed_'+part))
                self.assertEqual(task['error']['code'], 'stale_plan')
                self.assertEqual(self.transport.commands, [])

    def test_timing_and_deadlines_are_only_accepted_on_path_steps(self):
        target = list(arm_positions(self.transport.cache.snapshot(), 'left'))
        invalid = [
            {'kind': 'gripper', 'target_normalized': .5, 'trajectory_timing': 'scurve'},
            {'kind': 'gripper', 'target_normalized': .5, 'start_not_after_s': 101.},
            {'kind': 'joint_path', 'waypoints_rad': [target], 'trajectory_timing': 'instant'},
            {'kind': 'joint_path', 'waypoints_rad': [target], 'start_not_after_s': float('nan')},
        ]
        for step in invalid:
            with self.subTest(step=step), self.assertRaises(AgentError):
                self.prepare(step)
        self.assertEqual(self.transport.commands, [])

    def test_cartesian_plan_rejects_changed_waist_before_actuation(self):
        plan = self.prepare({"kind": "cartesian_delta", "delta_xyz_m": [0, 0, .005]})
        self.transport.state["waist"]["motor_states"][0]["position"] += .02
        self.transport.advance(.02)
        task = run_to_end(self.runtime, self.runtime.start_skill(plan["plan_id"], "waist_changed"))
        self.assertEqual(task["error"]["code"], "stale_plan")
        self.assertEqual(self.transport.commands, [])

    def test_gripper_settling_without_interval_records_actual_feedback(self):
        task = self.execute({"kind": "gripper", "target_normalized": .5}, "right")
        self.assertEqual(task["status"], "completed", task)
        episode = self.runtime.export_episode(task["execution_id"])
        settled = next(e["data"] for e in episode["events"] if e["kind"] == "gripper_feedback_settled")
        self.assertAlmostEqual(settled["raw_position"], 44.913)
        self.assertFalse(settled["target_position_verified"])
        self.assertIsNone(settled["grasp_verified"])
        memory = MemoryStore(Path(self.directory.name) / "memory")
        candidate = memory.ingest(episode)
        self.assertEqual(candidate["validation_scope"], "hardware_control")
        self.assertFalse(candidate["hardware_execution_ready"])
        self.assertEqual(len(memory.search("g1.sequence.right.v1", "hardware_control", self.backend.identity)), 1)

    def test_explicit_stop_resume_then_arm_action(self):
        task = self.execute({"kind": "stop_motion"})
        self.assertEqual(task["status"], "completed", task)
        self.assertEqual(self.transport.state["motion"]["mode"], 0)
        task = self.execute({"kind": "resume_motion"})
        self.assertEqual(task["status"], "completed", task)
        self.assertEqual(self.transport.state["motion"]["mode"], 1)
        target = list(arm_positions(self.transport.cache.snapshot(), "left"))
        target[0] += .005
        task = self.execute({"kind": "joint_path", "waypoints_rad": [target]})
        self.assertEqual(task["status"], "completed", task)
        self.assertEqual([c[0] for c in self.transport.commands[:2]], ["stop", "resume"])

    def test_stalled_contact_settles_without_claiming_grasp_or_target(self):
        def contact(side, target):
            self.transport.commands.append(("gripper", side, target))
            self.transport.state[side]["end_state"][0].update(position=118.0613, status=2)
        self.transport.gripper_target = contact
        task = self.execute({"kind": "gripper", "target_normalized": 1.0})
        self.assertEqual(task["status"], "completed", task)
        episode = self.runtime.export_episode(task["execution_id"])
        result = next(e["data"] for e in episode["events"] if e["kind"] == "gripper_feedback_settled")
        self.assertTrue(result["stalled"])
        self.assertEqual(result["raw_status"], 2)
        self.assertFalse(result["target_position_verified"])
        self.assertIsNone(result["grasp_verified"])
        task = self.execute({"kind": "gripper", "target_normalized": 1.0,
                             "expected_raw": [119, 121], "timeout_s": .5})
        self.assertEqual(task["error"]["code"], "action_timeout")

    def test_gripper_can_release_from_stalled_contact(self):
        motor = self.transport.state["left"]["end_state"][0]
        motor.update(position=118.0613, status=2)
        self.transport.advance(.02)
        def release(side, target):
            self.transport.commands.append(("gripper", side, target))
            self.transport.state[side]["end_state"][0].update(position=44.913, status=0)
        self.transport.gripper_target = release
        task = self.execute({"kind": "gripper", "target_normalized": .5,
                             "expected_raw": [43, 46]})
        self.assertEqual(task["status"], "completed", task)
        self.assertEqual(self.transport.commands, [("gripper", "left", .5)])

    def test_contact_does_not_override_fault_or_dropped_object(self):
        for status, fault in [(2, 1), (3, 0), (4, 0)]:
            with self.subTest(status=status, fault=fault):
                self.transport.state["left"]["end_state"][0]["status"] = status
                self.transport.state["body"]["left_end_error"] = fault
                self.transport.advance(.02)
                task = self.execute({"kind": "gripper", "target_normalized": .5})
                self.assertEqual(task["error"]["code"], "actuator_fault")
        self.assertEqual(self.transport.commands, [])

    def test_resume_rejects_fault_without_switching_mode(self):
        self.transport.state["motion"]["mode"] = 0
        self.transport.state["body"]["left_arm_error"] = 1
        self.transport.advance(.02)
        task = self.execute({"kind": "resume_motion"})
        self.assertEqual(task["error"]["code"], "actuator_fault")
        self.assertNotIn("resume", [c[0] for c in self.transport.commands])

    def test_limits_and_invalid_cartesian_input_rejected_without_commands(self):
        for step in ({"kind": "joint_path", "waypoints_rad": [[100]*7]},
                     {"kind": "cartesian_delta", "delta_xyz_m": [0, 1]},
                     {"kind": "cartesian_delta", "delta_xyz_m": [0, 0, float("nan")]},
                     {"kind": "gripper", "target_normalized": 2}):
            with self.assertRaises(AgentError):
                self.prepare(step)
        self.assertEqual(self.transport.commands, [])

    def test_cli_control_and_readonly_start_without_commands(self):
        for mode, expected in (("g1-control", True), ("g1-readonly", False)):
            args = SimpleNamespace(command="agent-serve", backend=mode, fault="none", action_delay=0,
                data_dir=Path(self.directory.name) / mode, perception=None, geometry=None, no_cameras=True)
            def inspect(runtime):
                self.assertEqual(runtime.backend.can_command, expected)
                self.assertEqual(runtime.backend.transport.commands, [])
                self.assertEqual(runtime.backend.transport.publishers_prepared, expected)
                self.assertIsNone(runtime.backend.geometry)
                return 0
            with patch("gpt_g1.g1_transport.NativeG1Transport", FakeNativeTransport), patch.object(agent_cli, "serve", inspect):
                self.assertEqual(agent_cli.run(args, ROOT), 0)
            self.assertTrue(FakeNativeTransport.instances[-1].closed)

    def test_rgbd_cli_adds_depth_subscriptions_without_command_capability(self):
        args = SimpleNamespace(command='agent-serve', backend='g1-readonly', fault='none', action_delay=0,
            data_dir=Path(self.directory.name)/'rgbd_readonly', perception=None, geometry=None,
            no_cameras=False, rgbd=True)
        def inspect(runtime):
            transport = runtime.backend.transport
            self.assertFalse(transport.can_command)
            self.assertEqual(transport.commands, [])
            for camera in ('head', 'hand_left', 'hand_right'):
                self.assertEqual(transport.config['camera_topics'][camera+'_depth'], '/camera/'+camera+'_depth')
            tools = AgentTools(runtime)
            status = tools.dispatch('rgbd_status', {})
            self.assertTrue(status['ok'])
            self.assertFalse(status['result']['head']['paired'])
            self.assertEqual(tools.dispatch('get_rgbd_frame', {'camera': 'head'})['error']['code'], 'missing_rgbd')
            self.assertEqual(transport.commands, [])
            return 0
        with patch('gpt_g1.g1_transport.NativeG1Transport', FakeNativeTransport), patch.object(agent_cli, 'serve', inspect):
            self.assertEqual(agent_cli.run(args, ROOT), 0)

    def test_native_publishers_preserve_message_fields_without_hardware(self):
        sent = []
        class Publisher:
            def __init__(self, topic): self.topic = topic
            def publish(self, message): sent.append((self.topic, message)); return 0
        class Node:
            def create_subscriber(self, *args, **kwargs): return object()
            def create_publisher(self, topic, *args): return Publisher(topic)
        dds = SimpleNamespace(init=lambda _: None, shutdown=lambda: None, Node=lambda _: Node(), qos=lambda **k: k)
        transport = NativeG1Transport({"locator_ip": "127.0.0.1", "discovery_uri": "http://127.0.0.1:1"},
                                     self.transport.cache, self.directory.name, commands_enabled=True, dds=dds)
        try:
            transport.open(cameras=False)
            transport.prepare_commands()
            self.assertEqual(sent, [])
            transport.bind_owner()
            transport.arm_target("right", [0]*7)
            transport.gripper_target("left", .5)
            transport.motion_resume()
            transport.motion_stop()
            self.assertEqual(sent[0][1].control_group, 8)
            self.assertEqual(list(sent[0][1].right_arm_joint_positions), [0]*7)
            self.assertEqual(list(sent[1][1].position), [.5])
            self.assertEqual(sent[2][1].control_mode, 1)
            self.assertEqual(sent[3][0], "/wbc/motion_stop")
        finally:
            transport.close()


if __name__ == "__main__":
    unittest.main()
