import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from gpt_g1.agent_contracts import AgentError
from gpt_g1.agent_runtime import AgentRuntime
from gpt_g1.g1_backend import G1Backend
from gpt_g1.g1_feedback import arm_positions, validate_parts
from gpt_g1.g1_kinematics import G1Kinematics
from gpt_g1.g1_motion_trial import EXCURSION_RAD, LIMITS, WristBackend, WristTransport, trial_request
from gpt_g1.g1_transport import NativeG1Transport
from test_g1_backend import FakeG1, ROOT, run_to_end


class WristTrialTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.fake = FakeG1()
        self.kin = G1Kinematics(ROOT / "assets/g1/model.urdf")
        self.initial = self.fake.cache.snapshot()

    def test_three_phases_complete_without_other_joint_or_gripper_commands(self):
        backend = WristBackend(self.fake.cache, self.fake, self.kin, self.initial, scope="fake_transport")
        with AgentRuntime(self.temp.name, backend) as runtime:
            plan = runtime.prepare_skill(trial_request(runtime.observe_scene()))
            for action in plan["actions"]:
                self.assertEqual(tuple(action["path"]["derivative_limits"]), tuple(LIMITS.values()))
            task = run_to_end(runtime, runtime.start_skill(plan["plan_id"], "roundtrip"))
            self.assertEqual(task["status"], "completed", task)
            self.assertEqual(task["command_count"], 3)
            start = arm_positions(self.initial, "right")
            for kind, side, target in self.fake.commands:
                self.assertEqual((kind, side), ("arm", "right"))
                self.assertEqual(target[:6], start[:6])
                self.assertLessEqual(abs(target[6] - start[6]), EXCURSION_RAD + 1e-10)
            self.assertLess(max(abs(a-b) for a, b in zip(start, arm_positions(self.fake.cache.snapshot(), "right"))), 1e-10)
            self.assertEqual(arm_positions(self.initial, "left"), arm_positions(self.fake.cache.snapshot(), "left"))
            backend.stop_probe = True
            plan = runtime.prepare_skill(trial_request(runtime.observe_scene(), hold=True))
            stop = run_to_end(runtime, runtime.start_skill(plan["plan_id"], "hold_stop"))
            self.assertEqual(stop["status"], "cancelled", stop)
            self.assertTrue(stop["stop"]["stop_confirmed"])

    def test_feedback_excursion_aborts_and_stops(self):
        backend = WristBackend(self.fake.cache, self.fake, self.kin, self.initial, scope="fake_transport")
        original = self.fake.advance
        def disturb(seconds):
            original(seconds)
            if self.fake.now > 100.2:
                self.fake.state["arms"]["position"][0] += .02
                self.fake.cache.ingest("arms", self.fake.state["arms"])
        self.fake.advance = disturb
        with AgentRuntime(self.temp.name, backend) as runtime:
            plan = runtime.prepare_skill(trial_request(runtime.observe_scene()))
            task = run_to_end(runtime, runtime.start_skill(plan["plan_id"], "unexpected_motion"))
            self.assertEqual(task["status"], "failed", task)
            self.assertEqual(task["error"]["code"], "trial_feedback_envelope")
            self.assertIn(("stop",), self.fake.commands)

    def test_transport_blocks_arbitrary_target_and_gripper_without_publishing(self):
        transport = WristTransport({}, self.fake.cache, Path(self.temp.name), commands_enabled=True)
        start = list(arm_positions(self.initial, "right"))
        transport.baseline = start
        for side, index, delta in (("left", 6, .001), ("right", 6, .1), ("right", 0, .01)):
            goal = list(start); goal[index] += delta
            with self.assertRaises(AgentError):
                transport.arm_target(side, goal)
        with self.assertRaises(AgentError):
            transport.gripper_target("right", .5)
        self.assertEqual(transport.command_count, 0)
        goal = list(start); goal[6] += .01
        with patch.object(NativeG1Transport, "arm_target") as publish:
            transport.arm_target("right", goal)
            publish.assert_called_once_with("right", goal, .15)

    def test_native_collision_arrays_are_checked(self):
        for key in ("collision_pairs", "collision_pairs_1", "collision_pairs_2"):
            message = copy.deepcopy(self.fake.state["motion"])
            message[key] = ["arm_right_link7"]
            self.fake.cache.ingest("motion", message)
            with self.assertRaises(AgentError) as error:
                validate_parts(self.fake.cache, "right", arm=True)
            self.assertEqual(error.exception.code, "motion_collision")

    def test_limit_configuration_cannot_raise_existing_maximum(self):
        for kwargs in ({"motion_limits": {**LIMITS, "velocity": 1}}, {"motion_limits": {"velocity": .01}},
                       {"tracking_error_rad": .2}, {"endpoint_error_rad": .1}):
            with self.assertRaises(AgentError):
                G1Backend(self.fake.cache, self.fake, self.kin, **kwargs)


if __name__ == "__main__":
    unittest.main()
