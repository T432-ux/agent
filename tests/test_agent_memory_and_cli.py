import copy
import hashlib
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import unittest

from gpt_g1.agent_contracts import AgentError, SKILL_ID
from gpt_g1.agent_memory import MemoryStore, timing_summary, write_json

ROOT = Path(__file__).resolve().parents[1]


def demonstration():
    return {"schema_version": "g1-demonstration-v1", "episode_id": "assisted_bread_example",
            "validation_scope": "hardware_observation_only", "outcome": "completed",
            "skill_id": SKILL_ID, "identity": {"robot_model": "test-model", "tcp_calibration": "unknown"},
            "human_interventions": [{"description": "Operator corrected the retreat direction"}],
            "source_evidence": [{"path": "example/result.json", "evidence_kind": "operator_annotation"}],
            "stage_annotations": [{"stage": "release", "evidence": "human_visual"}],
            "failure_cases": [{"condition": "near_head", "recovery": "scene_specific_operator_correction"}],
            "timing": {"interpretation": "historical intervals; inference time unknown"}}


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        self.store = MemoryStore(self.path / "memory")

    def test_assisted_demonstration_keeps_provenance_and_stays_candidate(self):
        value = demonstration()
        write_json(self.path / "episode.json", value)
        result = self.store.import_file(self.path / "episode.json")
        self.assertEqual(result["status"], "candidate")
        self.assertTrue(result["validation"]["human_assisted"])
        self.assertFalse(result["hardware_execution_ready"])
        self.assertEqual(result["validation"]["physical_validation_trials"], 0)
        self.assertEqual(result["human_interventions"], value["human_interventions"])
        self.assertEqual(result["failure_cases"], value["failure_cases"])
        self.assertEqual(result["source"]["sha256"], hashlib.sha256((self.path / "episode.json").read_bytes()).hexdigest())
        second = self.store.import_file(self.path / "episode.json")
        self.assertEqual(result, second)
        self.assertEqual(len(list((self.path / "memory").glob("candidate_*.json"))), 1)

    def test_lookup_filters_scope_and_calibration_identity(self):
        value = demonstration()
        self.store.ingest(value)
        self.assertEqual(self.store.search(SKILL_ID), [])
        self.assertEqual(len(self.store.search(SKILL_ID, "hardware_observation_only", value["identity"])), 1)
        self.assertEqual(self.store.search(SKILL_ID, "hardware_observation_only", {"robot_model": "different"}), [])

    def test_unannotated_logs_and_self_declared_hardware_validation_rejected(self):
        for value in ({"status": "completed"}, dict(demonstration(), validation_scope="hardware_verified"),
                      dict(demonstration(), human_interventions=None), dict(demonstration(), outcome="running")):
            with self.subTest(value=value), self.assertRaises(AgentError):
                self.store.ingest(value)

    def test_completed_mock_episode_requires_result_evidence(self):
        value = {"schema_version": "g1-episode-v1", "episode_id": "mock_example",
                 "validation_scope": "simulation_only", "outcome": "completed", "human_interventions": [],
                 "task": {"status": "completed", "task_verified": False}, "plan": {},
                 "events": [{"kind": "command_sent"}]}
        with self.assertRaises(AgentError):
            self.store.ingest(value)

    def test_metrics_separate_transition_from_command_and_virtual_time(self):
        rows = [("stage_started", 1, 0), ("command_sent", 2, 0), ("command_returned", 3, 10),
                ("stage_completed", 4, 10), ("stage_started", 4.2, 10), ("command_sent", 4.5, 10),
                ("completed", 6, 20)]
        events = [{"kind": k, "monotonic_s": t, "mock_virtual_time_s": v} for k, t, v in rows]
        metrics = timing_summary(events)
        self.assertAlmostEqual(metrics["stage_transition_gaps"]["p95_s"], .2)
        self.assertAlmostEqual(metrics["command_gaps_including_local_verification"]["p95_s"], 1.5)
        self.assertEqual(metrics["executor_wall_s"], 5)
        self.assertEqual(metrics["mock_virtual_duration_s"], 20)


class ServiceTests(unittest.TestCase):
    def test_live_jsonl_service_uses_events_and_no_sdk_or_network(self):
        # Reject network construction and hardware/model imports in the entire
        # child process, including CLI startup and the complete skill run.
        code = """
import importlib.abc, runpy, socket, sys
class NoHardware(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split('.')[0] in {'a2d_sdk', 'cosine_bus', 'ruckig', 'openai'}:
            raise AssertionError('Forbidden import: ' + fullname)
def no_network(*args, **kwargs):
    raise AssertionError('Network access forbidden in offline service')
sys.meta_path.insert(0, NoHardware())
socket.socket = no_network
socket.create_connection = no_network
runpy.run_module('gpt_g1', run_name='__main__')
"""
        with tempfile.TemporaryDirectory() as directory:
            env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), PYTHONDONTWRITEBYTECODE="1")
            process = subprocess.Popen([sys.executable, "-B", "-c", code, "agent-serve", "--data-dir", directory],
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                       text=True, env=env)
            messages, events = queue.Queue(), []

            def reader():
                for line in process.stdout:
                    messages.put(json.loads(line))

            thread = threading.Thread(target=reader, daemon=True)
            thread.start()

            def receive_response(request_id):
                for _ in range(200):
                    message = messages.get(timeout=8)
                    if message["type"] == "response" and message["id"] == request_id:
                        return message
                    if message["type"] == "event":
                        events.append(message["event"])
                self.fail("No matching response")

            def rpc(request_id, tool, arguments):
                process.stdin.write(json.dumps({"id": request_id, "tool": tool, "arguments": arguments}) + "\n")
                process.stdin.flush()
                return receive_response(request_id)

            try:
                self.assertEqual(messages.get(timeout=8)["type"], "ready")
                process.stdin.write("invalid JSON\n")
                process.stdin.flush()
                self.assertEqual(receive_response(None)["error"]["code"], "invalid_json")
                self.assertEqual(rpc("unknown", "eval", {})["error"]["code"], "unknown_tool")
                observed = rpc("observe", "observe_scene", {})["result"]
                plan = rpc("prepare", "prepare_skill", {
                    "skill_id": SKILL_ID, "object_id": "bread", "target_id": "green_box",
                    "observation_id": observed["observation_id"],
                    "constraints": {"allowed_parts": ["left_arm", "left_gripper"], "return_to_start": True}})["result"]
                started = rpc("start", "start_skill", {"plan_id": plan["plan_id"], "request_id": "unique"})["result"]
                duplicate = rpc("retry", "start_skill", {"plan_id": plan["plan_id"], "request_id": "unique"})["result"]
                self.assertEqual(started["execution_id"], duplicate["execution_id"])
                while not any(e["kind"] == "completed" for e in events):
                    message = messages.get(timeout=8)
                    self.assertEqual(message["type"], "event")
                    self.assertNotIn(message["event"]["kind"], {"failed", "cancelled"}, message)
                    events.append(message["event"])
                status = rpc("status", "get_task_status", {"execution_id": started["execution_id"]})["result"]
                self.assertEqual(status["status"], "completed")
                self.assertEqual(status["command_count"], 9)
                self.assertFalse(status["hardware_execution_ready"])
                process.stdin.close()
                self.assertEqual(process.wait(timeout=5), 0)
                self.assertEqual(process.stderr.read(), "")
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=5)
                if not process.stdin.closed:
                    process.stdin.close()
                thread.join(timeout=1)
                process.stdout.close()
                process.stderr.close()


if __name__ == "__main__":
    unittest.main()
