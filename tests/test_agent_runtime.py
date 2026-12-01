"""Contract/integration tests using only the synthetic backend."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
import os
from pathlib import Path
import selectors
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from gpt_g1.agent_backend import MockBackend
from gpt_g1.agent_contracts import AgentError, TERMINAL
from gpt_g1.agent_policy import bread_demo_intent, resolve_intent
from gpt_g1.agent_runtime import AgentRuntime
from gpt_g1.agent_tool import AgentTools

ROOT = Path(__file__).resolve().parents[1]


def prepare(runtime, **constraints):
    observation = runtime.observe_scene()
    intent = bread_demo_intent()
    intent["constraints"].update(constraints)
    return runtime.prepare_skill(resolve_intent(intent, observation))


def finish(runtime, task, timeout=15):
    deadline, cursor = time.monotonic() + timeout, 0
    while time.monotonic() < deadline:
        events = runtime.wait_for_events(task["execution_id"], cursor, .2)
        if events:
            cursor = events[-1]["seq"]
            if any(e["kind"] in TERMINAL for e in events):
                return runtime.get_task_status(task["execution_id"])
    raise AssertionError("Mock task failed to reach a terminal state")


def await_event(runtime, task, kind, timeout=5):
    deadline, cursor = time.monotonic() + timeout, 0
    while time.monotonic() < deadline:
        events = runtime.wait_for_events(task["execution_id"], cursor, .1)
        for event in events:
            if event["kind"] == kind:
                return event
        if events:
            cursor = events[-1]["seq"]
            if any(e["kind"] in TERMINAL for e in events):
                raise AssertionError(f"Task ended before {kind}: {events[-1]}")
    raise AssertionError(f"Missing event: {kind}")


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def runtime(self, **kwargs):
        runtime = AgentRuntime(self.temp.name, MockBackend(**kwargs))
        self.addCleanup(runtime.close)
        return runtime

    def execute(self, fault="none", **constraints):
        runtime = self.runtime(fault=fault)
        plan = prepare(runtime, **constraints)
        task = finish(runtime, runtime.start_skill(plan["plan_id"], "request1"))
        return runtime, task

    def test_success_advances_all_stages_and_restores_captured_state(self):
        runtime, task = self.execute()
        self.assertEqual(task["status"], "completed", task)
        self.assertTrue(task["task_verified"])
        self.assertEqual(task["command_count"], 9)
        self.assertEqual(task["routine_model_requests"], 0)
        self.assertFalse(task["hardware_execution_ready"])
        self.assertEqual(len({c["owner_thread"] for c in runtime.backend.commands}), 1)
        episode = runtime.export_episode(task["execution_id"])
        kinds = [e["kind"] for e in episode["events"]]
        self.assertEqual(kinds.count("stage_completed"), 7)
        self.assertLess(kinds.index("grasp_verified"), kinds.index("object_supported"))
        self.assertLess(kinds.index("object_supported"), kinds.index("release_verified"))
        final = runtime.observe_scene()
        self.assertFalse(final["gripper_open"])
        self.assertIsNone(final["held_object_id"])
        self.assertAlmostEqual(final["tcp_position_m"][0], .25)
        entities = {e["entity_id"]: e for e in final["entities"]}
        self.assertEqual(entities["bread"]["position_m"], entities["green_box"]["position_m"])

    def test_return_is_task_specific(self):
        runtime, task = self.execute(return_to_start=False)
        self.assertEqual(task["status"], "completed")
        self.assertEqual(task["command_count"], 7)
        self.assertNotIn("return", [c["name"] for c in runtime.backend.commands])

    def test_grasp_miss_never_transports_or_releases(self):
        runtime, task = self.execute("grasp_miss")
        self.assertEqual(task["error"]["code"], "predicate_failed")
        self.assertEqual([c["name"] for c in runtime.backend.commands], ["open", "approach", "close", "stop"])
        self.assertFalse(task["task_verified"])

    def test_missing_support_never_releases(self):
        runtime, task = self.execute("support_missing")
        self.assertEqual(task["stage"], "place_and_support")
        self.assertEqual(task["status"], "failed")
        self.assertNotIn("release", [c["name"] for c in runtime.backend.commands])
        self.assertEqual(runtime.observe_scene()["held_object_id"], "bread")

    def test_drop_during_transport_stops_before_endpoint_and_place(self):
        runtime, task = self.execute("drop_during_transport")
        self.assertEqual(task["error"]["code"], "grasp_lost")
        self.assertNotIn("place", [c["name"] for c in runtime.backend.commands])
        self.assertNotAlmostEqual(runtime.observe_scene()["tcp_position_m"][1], .4)
        self.assertTrue(task["stop"]["stop_confirmed"])

    def test_release_does_not_imply_task_success(self):
        runtime, task = self.execute("target_miss")
        self.assertEqual(task["status"], "failed")
        self.assertEqual(task["stage"], "withdraw_and_verify")
        self.assertFalse(task["task_verified"])
        self.assertNotIn("return", [c["name"] for c in runtime.backend.commands])

    def test_motion_timeout_blocks_following_commands(self):
        runtime, task = self.execute("motion_timeout", action_timeout_s=.2)
        self.assertEqual(task["error"]["code"], "action_timeout")
        self.assertIn("approach", [c["name"] for c in runtime.backend.commands])
        self.assertNotIn("close", [c["name"] for c in runtime.backend.commands])

    def test_fault_and_stale_feedback_are_distinct_failures(self):
        for fault, error in (("controller_error", "backend_fault"), ("feedback_stale", "stale_feedback")):
            with self.subTest(fault=fault), tempfile.TemporaryDirectory() as path:
                with AgentRuntime(path, MockBackend(fault=fault)) as runtime:
                    plan = prepare(runtime)
                    task = finish(runtime, runtime.start_skill(plan["plan_id"], "fault"))
                    self.assertEqual(task["error"]["code"], error)
                    self.assertNotIn("close", [c["name"] for c in runtime.backend.commands])

    def test_delayed_evidence_is_resampled_without_regrasp(self):
        runtime, task = self.execute("delayed_grasp_evidence")
        self.assertEqual(task["status"], "completed", task)
        self.assertEqual([c["name"] for c in runtime.backend.commands].count("close"), 1)
        self.assertTrue(any(e["kind"] == "verification_pending" for e in runtime.export_episode(task["execution_id"])["events"]))

    def test_repeated_source_sequence_is_rejected(self):
        class RepeatedFeedback(MockBackend):
            def feedback(self):
                return replace(super().feedback(), sequence=1)
        with AgentRuntime(self.temp.name, RepeatedFeedback()) as runtime:
            plan = prepare(runtime)
            task = finish(runtime, runtime.start_skill(plan["plan_id"], "repeat"))
            self.assertEqual(task["error"]["code"], "repeated_feedback")

    def test_cancel_during_motion_is_acknowledged_without_release(self):
        runtime = self.runtime(action_delay_s=.5)
        plan = prepare(runtime)
        task = runtime.start_skill(plan["plan_id"], "cancel")
        await_event(runtime, task, "command_sent")
        # Observation/status are available while the owner is executing.
        self.assertIn("observation_id", runtime.observe_scene())
        self.assertEqual(runtime.get_task_status(task["execution_id"])["status"], "running")
        runtime.cancel_task(task["execution_id"])
        result = finish(runtime, task)
        self.assertEqual(result["status"], "cancelled")
        self.assertTrue(result["stop"]["stop_confirmed"])
        self.assertNotIn("close", [c["name"] for c in runtime.backend.commands])
        self.assertEqual(runtime.cancel_task(task["execution_id"])["status"], "cancelled")

    def test_cancel_after_grasp_preserves_object(self):
        runtime = self.runtime(action_delay_s=.1)
        plan = prepare(runtime)
        task = runtime.start_skill(plan["plan_id"], "held_cancel")
        await_event(runtime, task, "grasp_verified")
        runtime.cancel_task(task["execution_id"])
        result = finish(runtime, task)
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(runtime.observe_scene()["held_object_id"], "bread")
        self.assertNotIn("release", [c["name"] for c in runtime.backend.commands])

    def test_concurrent_duplicate_requests_execute_once(self):
        runtime = self.runtime()
        plan = prepare(runtime)
        with ThreadPoolExecutor(max_workers=8) as pool:
            tasks = list(pool.map(lambda _: runtime.start_skill(plan["plan_id"], "same_request"), range(20)))
        self.assertEqual(len({t["execution_id"] for t in tasks}), 1)
        task = finish(runtime, tasks[0])
        self.assertEqual(task["command_count"], 9)
        self.assertEqual(len(runtime.backend.commands), 9)
        with self.assertRaisesRegex(AgentError, "already submitted"):
            runtime.start_skill(plan["plan_id"], "different_request")

    def test_request_id_conflict_is_rejected(self):
        runtime = self.runtime()
        first, second = prepare(runtime), prepare(runtime)
        runtime.start_skill(first["plan_id"], "conflict")
        with self.assertRaises(AgentError) as error:
            runtime.start_skill(second["plan_id"], "conflict")
        self.assertEqual(error.exception.code, "idempotency_conflict")

    def test_scene_or_calibration_change_invalidates_plan_without_commands(self):
        for change in ("scene", "calibration"):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as path:
                with AgentRuntime(path) as runtime:
                    plan = prepare(runtime)
                    if change == "scene":
                        runtime.backend.move_entity("bread", (.5, .2, .1))
                    else:
                        runtime.backend.change_identity(tcp_calibration="different")
                    task = finish(runtime, runtime.start_skill(plan["plan_id"], "stale"))
                    self.assertEqual(task["error"]["code"], "stale_plan")
                    self.assertEqual(runtime.backend.commands, [])

    def test_queued_plan_rechecks_actual_start_state(self):
        runtime = self.runtime()
        first, second = prepare(runtime), prepare(runtime)
        one = runtime.start_skill(first["plan_id"], "one")
        two = runtime.start_skill(second["plan_id"], "two")
        self.assertEqual(finish(runtime, one)["status"], "completed")
        self.assertEqual(finish(runtime, two)["error"]["code"], "stale_plan")
        self.assertEqual(len(runtime.backend.commands), 9)

    def test_queued_cancel_dispatches_nothing_for_cancelled_task(self):
        runtime = self.runtime(action_delay_s=.1)
        first, second = prepare(runtime), prepare(runtime)
        one = runtime.start_skill(first["plan_id"], "one")
        await_event(runtime, one, "command_sent")
        two = runtime.start_skill(second["plan_id"], "two")
        runtime.cancel_task(two["execution_id"])
        runtime.cancel_task(one["execution_id"])
        self.assertEqual(finish(runtime, two)["status"], "cancelled")
        self.assertEqual(runtime.get_task_status(two["execution_id"])["command_count"], 0)

    def test_expiry_and_stale_observation(self):
        runtime = self.runtime()
        observation = runtime.observe_scene()
        key = observation["observation_id"]
        runtime._observations[key] = replace(runtime._observations[key], captured_monotonic_s=time.monotonic()-10)
        with self.assertRaises(AgentError) as error:
            runtime.prepare_skill(resolve_intent(bread_demo_intent(), observation))
        self.assertEqual(error.exception.code, "stale_observation")
        plan = prepare(runtime)
        runtime._plans[plan["plan_id"]] = replace(runtime._plans[plan["plan_id"]], created_monotonic_s=time.monotonic()-500)
        with self.assertRaises(AgentError) as error:
            runtime.start_skill(plan["plan_id"], "expired")
        self.assertEqual(error.exception.code, "expired_plan")
        self.assertEqual(runtime.backend.commands, [])

    def test_data_directory_has_one_owner(self):
        self.runtime()
        with self.assertRaises(AgentError) as error:
            AgentRuntime(self.temp.name)
        self.assertEqual(error.exception.code, "runtime_in_use")

    def test_non_mock_backend_cannot_be_enabled(self):
        with self.assertRaises(AgentError) as error:
            AgentRuntime(self.temp.name, object())
        self.assertEqual(error.exception.code, "unsupported_backend")

    def test_owner_rejects_commands_from_tool_thread(self):
        runtime = self.runtime()
        with self.assertRaises(AgentError) as error:
            runtime.backend.stop("outside_owner")
        self.assertEqual(error.exception.code, "owner_conflict")

    def test_failed_stop_is_not_reported_as_confirmed(self):
        class StopFails(MockBackend):
            def stop(self, reason):
                raise RuntimeError("synthetic stop failure")
        with AgentRuntime(self.temp.name, StopFails(fault="grasp_miss")) as runtime:
            plan = prepare(runtime)
            task = finish(runtime, runtime.start_skill(plan["plan_id"], "stop_failure"))
            self.assertEqual(task["status"], "failed")
            self.assertFalse(task["stop"]["stop_confirmed"])

    def test_unpersistable_terminal_event_wakes_clients_and_disables_work(self):
        runtime = self.runtime()
        plan = prepare(runtime)
        original_emit = runtime._emit

        def fail_persistence(execution_id, kind, data):
            if kind in {"command_sent", "failed"}:
                raise OSError("synthetic full event store")
            original_emit(execution_id, kind, data)

        with patch.object(runtime, "_emit", fail_persistence):
            task = runtime.start_skill(plan["plan_id"], "storage_failure")
            with self.assertRaises(AgentError) as error:
                finish(runtime, task)
            self.assertEqual(error.exception.code, "runtime_failed")
        self.assertIn("runtime_error", runtime.get_task_status(task["execution_id"]))
        self.assertEqual([c["name"] for c in runtime.backend.commands], ["open", "stop"])
        with self.assertRaises(AgentError) as error:
            runtime.observe_scene()
        self.assertEqual(error.exception.code, "runtime_failed")

    def test_shutdown_cancels_tasks_and_is_idempotent(self):
        runtime = self.runtime(action_delay_s=.5)
        plan = prepare(runtime)
        task = runtime.start_skill(plan["plan_id"], "shutdown")
        await_event(runtime, task, "command_sent")
        runtime.close()
        runtime.close()
        with AgentRuntime(self.temp.name) as reopened:
            self.assertEqual(reopened.get_task_status(task["execution_id"])["status"], "cancelled")
            self.assertEqual(reopened.backend.commands, [])

    def test_process_crash_preserves_ids_and_never_replays(self):
        code = """
import json, sys, threading
from gpt_g1.agent_backend import MockBackend
from gpt_g1.agent_runtime import AgentRuntime
from gpt_g1.agent_policy import bread_demo_intent, resolve_intent
r = AgentRuntime(sys.argv[1], MockBackend(action_delay_s=10))
o = r.observe_scene()
p = r.prepare_skill(resolve_intent(bread_demo_intent(), o))
t = r.start_skill(p['plan_id'], 'crashed_request')
print(json.dumps(t), flush=True)
threading.Event().wait(30)
"""
        env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), PYTHONDONTWRITEBYTECODE="1")
        process = subprocess.Popen([sys.executable, "-B", "-c", code, self.temp.name],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                self.assertTrue(selector.select(5), "Child did not create a durable task")
            task = json.loads(process.stdout.readline())
            process.kill()
            process.wait(timeout=5)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
            process.stdout.close()
            process.stderr.close()
        with AgentRuntime(self.temp.name) as runtime:
            saved = runtime.get_task_status(task["execution_id"])
            self.assertEqual(saved["status"], "interrupted")
            self.assertIsNone(saved["stop"]["stop_confirmed"])
            duplicate = runtime.start_skill(task["plan_id"], "crashed_request")
            self.assertEqual(duplicate["execution_id"], task["execution_id"])
            self.assertEqual(duplicate["status"], "interrupted")
            self.assertEqual(runtime.backend.commands, [])

    def test_tool_surface_rejects_malformed_or_extra_arguments(self):
        runtime = self.runtime()
        tools = AgentTools(runtime)
        for name, payload in (("observe_scene", {"execute": True}), ("shell", {"cmd": "anything"}),
                              ("start_skill", {"plan_id": [], "request_id": "ok"}),
                              ("wait_for_events", {"after_seq": True}),
                              ("wait_for_events", {"timeout_s": float("nan")}),
                              ("cancel_task", [])):
            with self.subTest(name=name, payload=payload):
                self.assertFalse(tools.dispatch(name, payload)["ok"])
        for changes in ({"allowed_parts": [None, 1]}, {"return_to_start": 1},
                        {"action_timeout_s": float("inf")}, {"verification_attempts": True}):
            observation = runtime.observe_scene()
            intent = bread_demo_intent()
            request = resolve_intent(intent, observation)
            request["constraints"].update(changes)
            self.assertFalse(tools.dispatch("prepare_skill", request)["ok"])
        self.assertEqual(runtime.backend.commands, [])


if __name__ == "__main__":
    unittest.main()
