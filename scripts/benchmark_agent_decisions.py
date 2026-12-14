"""Exercise RPent's real CLI against a scripted loopback planner and a mock-only G1 service."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid


ROOT = Path(__file__).resolve().parents[1]
RPENT = ROOT / "integrations/RPent"


SELECTION_CASES = ("correct_pair", "wrong_object", "wrong_target", "wrong_both")


def selection_scene(output):
    scene = json.loads((ROOT / "docs/examples/generic_scene.json").read_text(encoding="utf8"))
    scene["entities"].extend([
        {"entity_id": "piece_43", "kind": "graspable",
         "position_m": [.59, .11, .13], "size_m": [.06, .04, .05]},
        {"entity_id": "holder_28", "kind": "container",
         "position_m": [.23, .35, .14], "size_m": [.17, .16, .12]},
    ])
    path = output / "selection_scene.json"
    path.write_text(json.dumps(scene, indent=2), encoding="utf8")
    return path


def replay(executor, directory, scenario, scene):
    from tests.e2e_tests.offline_planner_server import OFFLINE_MODEL_NAME, OfflinePlannerServer, ScriptedToolCall

    entities = json.loads(scene.read_text(encoding="utf8"))["entities"]
    objects, targets = [
        [row["entity_id"] for row in sorted(entities, key=lambda row: row["position_m"][0]) if row["kind"] == kind]
        for kind in ("graspable", "container")
    ]
    expected = {"object_id": objects[-1], "target_id": targets[0]}
    valid = {
        "object_id": objects[0] if scenario in ("wrong_object", "wrong_both") else expected["object_id"],
        "target_id": targets[-1] if scenario in ("wrong_target", "wrong_both") else expected["target_id"],
    }
    selection = scenario in SELECTION_CASES
    first_tool = "observe_scene" if scenario == "observe_scene" or selection else "inspect_pick_place"
    fault = scenario if scenario in ("grasp_miss", "delayed_grasp_evidence") else None
    implicit = scenario == "auto_roles" or fault is not None
    calls = [] if implicit else [ScriptedToolCall(first_tool, {})]
    if scenario in ("rejected", "corrected"):
        calls.append(ScriptedToolCall("run_pick_place", dict(valid, target_id="unregistered_target")))
    if scenario != "rejected":
        calls.append(ScriptedToolCall("run_pick_place", {} if implicit else valid))
    status = "stuck" if scenario in ("rejected", "grasp_miss") else "success"
    calls.append(ScriptedToolCall("finish", {"status": status, "summary": "Mock fixture only"}))
    environment = dict(os.environ, OPENAI_API_KEY="offline-fixture", NO_PROXY="127.0.0.1,localhost",
                       no_proxy="127.0.0.1,localhost", PYTHONDONTWRITEBYTECODE="1")
    with OfflinePlannerServer(tuple(calls)) as server:
        command = [
            sys.executable, "-m", "rpent.cli.main", "--robot", "g1", "--planner", "api",
            "--model", "openai-chat:"+OFFLINE_MODEL_NAME, "--base-url", server.base_url,
            "--max-turns", "4", "--planner-timeout-s", "30", "--no-images", "--g1-eval-label", scenario,
            "--g1-backend", "mock", "--g1-python", str(executor), "--g1-mock-scene", str(scene),
            "--output-dir", str(directory),
        ]
        if fault:
            command.extend(["--g1-mock-fault", fault])
        if selection:
            command.extend(["--g1-instruction", "Place the graspable object with the largest base_link x "
                            "in the container with the smallest base_link x. Withdraw without moving other objects."])
        subprocess.run(command, env=environment, cwd=RPENT, timeout=75, check=True)
        server.assert_complete()
    report = json.loads((directory / "g1_metrics.json").read_text(encoding="utf8"))
    if report["validation_scope"] != "simulation_only" or report["model_requests"]["count"] != len(calls):
        raise RuntimeError("Unexpected planner or execution scope")
    if report["tool_call_responses"]["count"] != len(calls):
        raise RuntimeError("Expected one complete tool call per scripted response")
    if report["finish_status"] != status or report["planner_error"] or report["evaluation_label"] != scenario:
        raise RuntimeError("Unexpected planner outcome")
    if report["mock_fault"] != fault or report["request_budget_exhausted"] or report["planner_timeout"]:
        raise RuntimeError("Unexpected mock condition or early termination")
    if scenario in ("rejected", "corrected"):
        if report["tools"]["run_pick_place"]["failed"] != 1 or "unspecified" in report["tool_error_codes"]:
            raise RuntimeError("Expected one typed rejection")
    if scenario == "rejected":
        if report["executions"] or report["object_task_success_verified"]:
            raise RuntimeError("Invalid target must be rejected before execution")
    elif scenario == "grasp_miss":
        failed, = report["executions"]
        if (report["object_task_success_verified"] or failed["outcome"] != "failed"
                or failed["error_code"] != "predicate_failed" or failed["interrupted_stage"] != "close_and_verify"
                or failed["command_count"] != 3 or failed["verification_pending"] < 1):
            raise RuntimeError("Failed grasp must stop before transport without a successful verdict")
    elif not report["object_task_success_verified"] or report["pick_place"]["executions"] != 1:
        raise RuntimeError("Expected one independently checked mock execution")
    if scenario == "delayed_grasp_evidence" and report["executions"][0]["verification_pending"] != 1:
        raise RuntimeError("Expected one local feedback retry without extra model calls")
    if status == "success":
        goal, = report["pick_place"]["goals"]
        if not goal["first_verified"] or any(goal[key] != value for key, value in valid.items()):
            raise RuntimeError("Execution trace does not match the scripted tool call")
    return report["tools"].get(first_tool, {}).get("text_bytes", 0), report["scenario_key"], expected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trials", type=int, default=1, help="Repetitions per scenario")
    parser.add_argument("--check-selection", action="store_true",
                        help="Audit correct and incorrect choices with two objects and two containers")
    parser.add_argument("--executor-python", type=Path, default=ROOT/".venv/bin/python")
    parser.add_argument("--output-dir", type=Path, default=ROOT/"runs"/("decision_fixture_"+uuid.uuid4().hex[:10]))
    args = parser.parse_args()
    if not 1 <= args.trials <= 100:
        parser.error("Use 1..100 trials per scenario")
    executor = args.executor_python.absolute()
    if not executor.is_file():
        parser.error("--executor-python must point at the G1 Python interpreter")
    output = args.output_dir.absolute()
    output.mkdir(parents=True, exist_ok=False)
    sys.path.insert(0, str(RPENT))
    paths = []
    scenarios = SELECTION_CASES if args.check_selection else (
        "observe_scene", "inspect_pick_place", "auto_roles", "rejected", "corrected",
        "grasp_miss", "delayed_grasp_evidence")
    scene = selection_scene(output) if args.check_selection else ROOT / "docs/examples/generic_scene.json"
    goals = {}
    payloads = {scenario: [] for scenario in scenarios}
    for index in range(args.trials):
        for scenario in scenarios[::1 if index % 2 == 0 else -1]:
            directory = output / f"{scenario}_{index+1:03d}"
            size, key, expected = replay(executor, directory, scenario, scene)
            if goals.setdefault(key, expected) != expected:
                raise RuntimeError("Conflicting task annotation")
            payloads[scenario].append(size)
            paths.append(str(directory))
    goal_file = output / "goals.json"
    goal_file.write_text(json.dumps({"schema_version": "g1-eval-goals-v1", "scenarios": goals}, indent=2),
                         encoding="utf8")
    subprocess.run([
        str(executor), "-m", "gpt_g1", "agent-evaluate-runs", "--reports",
        *paths, "--goal-file", str(goal_file),
        "--output", str(output/"comparison.json"),
    ], env=dict(os.environ, PYTHONPATH=str(ROOT/"src")), cwd=ROOT, check=True)
    if args.check_selection:
        summary = json.loads((output / "comparison.json").read_text(encoding="utf8"))
        for group in summary["groups"]:
            scenario = group["conditions"]["evaluation_label"]
            expected_outcome = "verified_first" if scenario == "correct_pair" else scenario
            if (group["runs_with_verified_final_task"] != args.trials
                    or group["requested_goal"]["outcomes"] != {expected_outcome: args.trials}):
                raise RuntimeError("Goal scoring failed to distinguish selection from execution")
    print(json.dumps({"scope": "scripted_loopback_only", "scene_tool_text_bytes": payloads,
                      "output_dir": str(output)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
