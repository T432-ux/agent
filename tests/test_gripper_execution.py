"""Exercise the worker using fake DDS; never connect to a robot."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from gpt_g1 import gripper_test as gripper


class GripperExecutionTests(unittest.TestCase):
    def run_worker(self, execute=True, fault_after_first=False):
        # These are test responses for the fixed visible cycle, not a runtime
        # calibration or a claim about how the physical gripper will respond.
        raw_positions = {0.5: 44.913, 0.6: 58.920, 0.7: 74.992,
                         0.8: 92.600, 0.9: 111.627, 1.0: 120.0}
        now = 100.0
        position = 120.0
        published = []
        subscribers = {}
        messages = {
            "/hal/right_ee_data": {
                "type": 2, "controlled": True, "name": ["right_gripper_joint1"],
                "end_state": [{"position": position, "enable": True, "status": 0}],
            },
            "/hal/whole_body_status": {
                "right_end_model": "omnipicker", "right_end_error": 0,
                "right_arm_estop": False, "chassis_error": 4097,
                "neck_error": 4294967295,
            },
        }

        class Event:
            def is_set(self):
                return False

            def wait(self, seconds):
                nonlocal now
                now += seconds

        class Capture(gripper.Capture):
            def copy(self):
                from google.protobuf.json_format import ParseDict
                raw = {}
                stamp = int(now * 1e9)
                for key, topic in (("right", "/hal/right_ee_data"),
                                   ("body", "/hal/whole_body_status")):
                    kind, _ = subscribers[topic]
                    data = messages[topic]
                    data["header"] = {"stamp": {"sec": stamp // 10**9,
                                                  "nanosec": stamp % 10**9}}
                    message = ParseDict(data, kind())
                    raw[key] = (now - 0.001, message.SerializeToString())
                return raw, list(self.commands), now

        class Publisher:
            def publish(self, command):
                target = command.position[0]
                published.append(target)
                messages["/hal/right_ee_data"]["end_state"][0]["position"] = raw_positions[target]
                if fault_after_first:
                    messages["/hal/whole_body_status"]["right_end_error"] = 1
                subscribers[gripper.RIGHT_TOPIC][1](command.SerializeToString())
                return 1

        class Node:
            def __init__(self, name):
                self.list_publisher, self.list_client, self.list_service = [], [], []

            def create_subscriber(self, topic, kind, qos, callback, raw):
                subscribers[topic] = (kind, callback)
                return object()

            def create_publisher(self, topic, kind, qos):
                if topic != gripper.RIGHT_TOPIC:
                    raise AssertionError(f"Unexpected actuator publisher: {topic}")
                publisher = Publisher()
                self.list_publisher.append(publisher)
                return publisher

        dds = types.SimpleNamespace(init=lambda name: True, shutdown=lambda: None,
                                    Node=Node, qos=lambda **kwargs: kwargs)
        bus = types.ModuleType("cosine_bus")
        bus.__path__ = []
        bridge = types.ModuleType("cosine_bus.agibotdds_py3")
        bridge.agibotdds = dds
        reader = types.ModuleType("read_arm_state")
        reader.verify_route = lambda *args: [{"fake_route": True}]
        modules = {"cosine_bus": bus, "cosine_bus.agibotdds_py3": bridge,
                   "read_arm_state": reader}
        with tempfile.TemporaryDirectory() as directory, \
                patch.dict(sys.modules, modules), patch.dict(os.environ), \
                patch.object(sys, "path", list(sys.path)), \
                patch.object(gripper, "Capture", Capture), \
                patch.object(gripper.time, "monotonic", lambda: now), \
                patch.object(gripper.threading, "Event", Event), \
                patch.object(gripper.signal, "signal"), redirect_stdout(io.StringIO()):
            code = gripper.worker(directory, execute, cycle="visible")
            result = json.loads((Path(directory) / "result.json").read_text())
        return code, result, published

    def test_visible_cycle_with_chassis_alarm_needs_no_scene_review(self):
        code, result, published = self.run_worker()
        self.assertEqual(code, 0, result["failure"])
        self.assertEqual(published, list(gripper.VISIBLE_TARGETS))
        self.assertEqual(result["result"], "right_visible_cycle_feedback_confirmed")
        self.assertEqual(result["final"]["body"]["message"]["chassis_error"], 4097)
        self.assertTrue(all(event["response_confirmed"] for event in result["commands"]))
        self.assertEqual(result["command_publishers_created"], 1)

    def test_observation_does_not_create_a_publisher(self):
        code, result, published = self.run_worker(execute=False)
        self.assertEqual(code, 0, result["failure"])
        self.assertEqual(result["command_publishers_created"], 0)
        self.assertEqual(published, [])

    def test_right_gripper_fault_stops_following_targets(self):
        code, result, published = self.run_worker(fault_after_first=True)
        self.assertEqual(code, 2)
        self.assertIn("right-gripper diagnostic", result["failure"])
        self.assertEqual(published, [0.9])
        self.assertNotIn("response_confirmed", result["commands"][0])


if __name__ == "__main__":
    unittest.main()
