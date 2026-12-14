import copy
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from gpt_g1.agent_contracts import AgentError, TERMINAL
from gpt_g1.agent_runtime import AgentRuntime
from gpt_g1.g1_backend import G1Backend
from gpt_g1.g1_feedback import FeedbackCache, EvidenceStore, DetectorEvidence, arm_positions, validate_parts
from gpt_g1.g1_kinematics import G1Kinematics
from gpt_g1.g1_transport import NativeG1Transport, TOPICS
from gpt_g1.agent_trajectory import interpolate

ROOT = Path(__file__).resolve().parents[1]


def recorded_state():
    return json.loads((ROOT / "runs/left_bread_to_green_box_20261026_152718/initial_state.json").read_text())["state"]


class FakeG1:
    """Responds with actual G1 message layouts, not semantic grasp booleans."""
    can_command = True

    def __init__(self, *, freeze=None, follow=True, stop_ack=True, initial_state=None):
        self.now, self.owner = 100.0, None
        self.cache = FeedbackCache(clock=lambda: self.now)
        initial = recorded_state() if initial_state is None else initial_state
        self.state = {k: copy.deepcopy(v["message"]) for k, v in initial.items() if k in TOPICS}
        self.commands, self.pending = [], {}
        self.freeze, self.follow, self.stop_ack = freeze, follow, stop_ack
        self.advance(.02)
        self.advance(.02)

    def bind_owner(self):
        self.owner = threading.get_ident()

    def advance(self, seconds):
        self.now += seconds
        if self.follow:
            for side, values in self.pending.items():
                offset = 0 if side == "left" else 7
                self.state["arms"]["position"][offset:offset+7] = list(values)
        for key, message in self.state.items():
            if key != "motion" and not (key == self.freeze and self.now > 100.04):
                ns = 1_000_000_000_000 + int(self.now * 1e9)
                message["header"]["stamp"] = {"sec": ns // 10**9, "nanosec": ns % 10**9}
            self.cache.ingest(key, message)

    def arm_target(self, side, positions, lifetime=.15):
        assert self.owner == threading.get_ident()
        self.commands.append(("arm", side, tuple(positions)))
        self.pending[side] = positions

    def gripper_target(self, side, target):
        assert self.owner == threading.get_ident()
        self.commands.append(("gripper", side, target))
        self.state[side]["end_state"][0]["position"] = {.5: 44.913, .6: 58.92, 1.: 120.}[target]

    def motion_stop(self):
        assert self.owner == threading.get_ident()
        self.commands.append(("stop",))
        if self.stop_ack:
            self.state["motion"]["mode"] = 0
        self.pending.clear()


def run_to_end(runtime, task):
    cursor = 0
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        events = runtime.wait_for_events(task["execution_id"], cursor, .1)
        if events:
            cursor = events[-1]["seq"]
            if any(e["kind"] in TERMINAL for e in events):
                return runtime.get_task_status(task["execution_id"])
    raise AssertionError("Task did not finish")


class BackendTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.kinematics = G1Kinematics(ROOT / "assets/g1/model.urdf")

    def create(self, fake=None):
        fake = fake or FakeG1()
        backend = G1Backend(fake.cache, fake, self.kinematics, scope="fake_transport")
        runtime = AgentRuntime(self.temp.name, backend)
        self.addCleanup(runtime.close)
        return fake, backend, runtime

    def plan(self, runtime, steps):
        world = runtime.observe_scene()
        return runtime.prepare_skill({"skill_id": "g1.sequence.left.v1", "observation_id": world["observation_id"],
                                      "constraints": {"allowed_parts": ["left_arm", "left_gripper"]}, "steps": steps})

    def test_joint_and_gripper_sequence_uses_one_backend_and_feedback(self):
        fake, backend, runtime = self.create()
        start = list(arm_positions(fake.cache.snapshot(), "left"))
        goal = list(start); goal[0] += .01
        plan = self.plan(runtime, [{"kind": "joint_path", "waypoints_rad": [goal]},
                                   {"kind": "gripper", "target_normalized": .5, "expected_raw": [43, 46]},
                                   {"kind": "joint_path", "waypoints_rad": [start]},
                                   {"kind": "gripper", "target_normalized": 1., "expected_raw": [119, 121]}])
        task = run_to_end(runtime, runtime.start_skill(plan["plan_id"], "sequence"))
        self.assertEqual(task["status"], "completed", task)
        self.assertEqual(task["validation_scope"], "fake_transport")
        self.assertEqual(task["command_count"], 4)
        self.assertEqual(arm_positions(fake.cache.snapshot(), "left"), tuple(start))
        self.assertEqual(fake.state["body"]["chassis_error"], 4097)
        self.assertNotIn("stop", [c[0] for c in fake.commands])
        self.assertIsNone(backend.observe().to_dict()["grasp_verified"])

    def test_readonly_transport_has_no_publishers_even_when_command_requested(self):
        class Node:
            def create_subscriber(self, *args, **kwargs): return object()
            def create_publisher(self, *args, **kwargs): raise AssertionError("Forbidden publisher")
        class DDS:
            init = staticmethod(lambda name: None)
            shutdown = staticmethod(lambda: None)
            Node = staticmethod(lambda name: Node())
            qos = staticmethod(lambda **kwargs: kwargs)
        transport = NativeG1Transport({"locator_ip": "127.0.0.1", "discovery_uri": "http://127.0.0.1:1"},
                                      FeedbackCache(), Path(self.temp.name), dds=DDS())
        transport.open(cameras=False)
        try:
            self.assertEqual(len(transport._subscriptions), 7)
            for call in (lambda: transport.arm_target("left", [0]*7), lambda: transport.gripper_target("left", .5), transport.motion_stop):
                with self.assertRaises(AgentError) as error: call()
                self.assertEqual(error.exception.code, "read_only")
            self.assertEqual(transport.publisher_count, 0)
        finally:
            transport.close()

    def test_runtime_rejects_readonly_start_before_queueing(self):
        fake = FakeG1(); fake.can_command = False
        _, _, runtime = self.create(fake)
        plan = self.plan(runtime, [{"kind": "gripper", "target_normalized": .5, "expected_raw": [43, 46]}])
        with self.assertRaises(AgentError) as error:
            runtime.start_skill(plan["plan_id"], "forbidden")
        self.assertEqual(error.exception.code, "read_only")
        self.assertEqual(fake.commands, [])

    def test_nonfollowing_arm_times_out_then_requires_stop_feedback(self):
        fake, _, runtime = self.create(FakeG1(follow=False))
        goal = list(arm_positions(fake.cache.snapshot(), "left")); goal[0] += .02
        plan = self.plan(runtime, [{"kind": "joint_path", "waypoints_rad": [goal], "timeout_s": .2},
                                   {"kind": "gripper", "target_normalized": .5, "expected_raw": [43, 46]}])
        task = run_to_end(runtime, runtime.start_skill(plan["plan_id"], "timeout"))
        self.assertEqual(task["error"]["code"], "action_timeout")
        self.assertTrue(task["stop"]["stop_confirmed"])
        self.assertNotIn("gripper", [c[0] for c in fake.commands])

    def test_missing_stop_ack_is_not_success(self):
        fake, _, runtime = self.create(FakeG1(follow=False, stop_ack=False))
        goal = list(arm_positions(fake.cache.snapshot(), "left")); goal[0] += .02
        plan = self.plan(runtime, [{"kind": "joint_path", "waypoints_rad": [goal], "timeout_s": .2}])
        task = run_to_end(runtime, runtime.start_skill(plan["plan_id"], "no_stop"))
        self.assertFalse(task["stop"]["stop_confirmed"])

    def test_gripper_stable_at_wrong_position_does_not_pass(self):
        fake, _, runtime = self.create()
        plan = self.plan(runtime, [{"kind": "gripper", "target_normalized": .5, "expected_raw": [58, 60], "timeout_s": .4}])
        task = run_to_end(runtime, runtime.start_skill(plan["plan_id"], "wrong_position"))
        self.assertEqual(task["error"]["code"], "action_timeout")
        self.assertIsNone(task["stop"]["stop_confirmed"])

    def test_gripper_close_cannot_satisfy_grasp_predicate(self):
        fake, _, runtime = self.create()
        plan = self.plan(runtime, [{"kind": "gripper", "target_normalized": 1, "expected_raw": [119, 121]},
                                   {"kind": "verify", "predicate": "grasp", "object_id": "bread", "calibration_id": "unknown"}])
        task = run_to_end(runtime, runtime.start_skill(plan["plan_id"], "no_grasp"))
        self.assertEqual(task["error"]["code"], "evidence_missing")

    def test_frozen_source_is_detected_despite_new_receipts(self):
        fake = FakeG1(freeze="arms")
        for _ in range(20): fake.advance(.02)
        with self.assertRaises(AgentError) as error:
            validate_parts(fake.cache, "left", arm=True)
        self.assertEqual(error.exception.code, "repeated_feedback")

    def test_joint_names_are_mapped_not_assumed(self):
        state = recorded_state()
        expected = arm_positions(state, "left")
        state["arms"]["message"]["name"].reverse()
        state["arms"]["message"]["position"].reverse()
        self.assertEqual(arm_positions(state, "left"), expected)

    def test_evidence_expires_and_has_calibration_binding(self):
        clock = [10.]
        store = EvidenceStore(lambda: clock[0])
        store.update(DetectorEvidence("grasp", True, "bread", None, 10, "test_detector", "calib"))
        store.require("grasp", "bread", None, "calib")
        with self.assertRaises(AgentError): store.require("grasp", "bread", None, "different")
        clock[0] = 11
        with self.assertRaises(AgentError): store.require("grasp", "bread", None, "calib")

    def test_native_polling_joins_reader_and_deletes_handles_before_shutdown(self):
        deleted = []
        class Node:
            def __init__(self, name):
                self.node = name
                self.list_subscriber, self.list_publisher = [], []
                self.subs, self.callbacks = {}, {}
            def register_message(self, descriptor): pass
            def create_subscriber(self, *a, **kw): raise AssertionError("Foreign callback path must not be used")
        native = SimpleNamespace(PyNode_create_subscriber=lambda node, topic, cls, qos: topic,
            PySubscriber_subscribe=lambda handle, block: b"",
            delete_PySubscriber=lambda handle: deleted.append(handle),
            delete_PyPublisher=lambda handle: deleted.append(handle))
        dds = SimpleNamespace(_AGIBOTDDS=native, Node=Node, init=lambda name: None,
                              qos=lambda **kw: SimpleNamespace(QoS=object()), shutdown=lambda: deleted.append("shutdown"))
        transport = NativeG1Transport({"locator_ip": "127.0.0.1", "discovery_uri": "http://127.0.0.1:1"},
                                      FeedbackCache(), Path(self.temp.name), dds=dds)
        transport.open(cameras=False)
        transport.close()
        self.assertFalse(transport._state_thread.is_alive())
        self.assertEqual(len(deleted), 8)
        self.assertEqual(deleted[-1], "shutdown")
        self.assertEqual(transport.publisher_count, 0)

    def test_native_polling_drains_backlog_before_sleeping(self):
        from collections import deque
        queues = {"arms": deque([b"old", b"middle", b"current"]), "body": deque([b"healthy"])}
        seen = []
        def receive(handle, block):
            return queues[handle].popleft() if queues[handle] else b""
        native = SimpleNamespace(PySubscriber_subscribe=receive)
        transport = NativeG1Transport({}, FeedbackCache(), Path(self.temp.name),
                                      dds=SimpleNamespace(_AGIBOTDDS=native))
        transport._poll_subscriptions = [(key, key, lambda payload, key=key: seen.append((key, payload)), None)
                                         for key in queues]
        def stop_after_cycle(seconds):
            self.assertEqual(seen, [("arms", b"old"), ("arms", b"middle"), ("arms", b"current"), ("body", b"healthy")])
            transport._stop.set()
        with patch.object(transport._stop, "wait", stop_after_cycle):
            transport._poll_states()

    def test_native_polling_bounds_busy_topic_and_obeys_shutdown(self):
        seen = []
        native = SimpleNamespace(PySubscriber_subscribe=lambda handle, block: b"packet")
        transport = NativeG1Transport({}, FeedbackCache(), Path(self.temp.name),
                                      dds=SimpleNamespace(_AGIBOTDDS=native))
        def other_topic(payload):
            seen.append("body")
            transport._stop.set()
        transport._poll_subscriptions = [("arms", "arms", lambda payload: seen.append("arms"), None),
                                         ("body", "body", other_topic, None)]
        transport._poll_states()
        self.assertEqual(seen, ["arms"] * 64 + ["body"])

    def test_cancel_during_g1_stream_requires_feedback_stop_confirmation(self):
        fake = FakeG1()
        backend = G1Backend(fake.cache, fake, self.kinematics, scope="fake_transport")
        backend.bind_owner()
        start = list(arm_positions(fake.cache.snapshot(), "left")); goal = list(start); goal[0] += .03
        path = interpolate([start, goal], coordinate_unit="radian", velocity=.1, acceleration=.15, jerk=.6)
        cancel = threading.Event()
        advance = fake.advance
        def advancing(seconds):
            advance(seconds)
            if fake.now > 100.1: cancel.set()
        fake.advance = advancing
        with self.assertRaises(AgentError) as raised:
            backend.move("left", path, 2, cancel, lambda *args: None)
        self.assertEqual(raised.exception.code, "cancelled")
        self.assertTrue(backend.stop("cancelled")["stop_confirmed"])
        self.assertFalse(any(c[0] == "gripper" for c in fake.commands))


if __name__ == "__main__": unittest.main()
