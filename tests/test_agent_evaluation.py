import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from gpt_g1.agent_contracts import AgentError
from gpt_g1.agent_evaluation import evaluate_runs


def fixture(run_id):
    return {
        "schema_version": "g1-metrics-v1", "run_id": run_id, "scenario_key": "demo",
        "backend": "mock", "validation_scope": "simulation_only", "planner": "api",
        "model": "fixture", "reasoning_effort": "low", "max_turns": 8, "timeout_s": 60,
        "rgbd": False, "sam3": False, "interactive": False, "wall_ms": 500.0,
        "tool_union_ms": 100, "unattributed_ms": 370, "planner_error": False,
        "tool_trace_available": True, "usage": {"turns_used": 1, "total_output_tokens": 50},
        "api_cycles": [{"model_ms": 30, "cycle_ms": 130, "model_ok": True}],
        "object_task_success_verified": False, "finish_status": "success", "assessment": "agent_observation",
        "pick_place": {"calls": 0, "executions": 0, "goals": [], "failed_executor_ms": 0},
        "search_statuses": {}, "stale_queries": 0, "region_failures": 0, "executions": [],
    }


def executed(run_id, *choices):
    report = fixture(run_id)
    groups = {}
    for index, (item, target, outcome) in enumerate(choices):
        passed = outcome == "completed"
        report["executions"].append({
            "kind": "pick_place", "execution_id": f"exec_{index}", "scope": "simulation_only",
            "object_id": item, "target_id": target, "outcome": outcome,
            "task_verified": passed, "object_task_success": passed,
        })
        groups.setdefault((item, target), []).append(passed)
    report["pick_place"].update(calls=len(choices), executions=len(choices),
                                unconfirmed=sum(row[-1] == "unconfirmed" for row in choices))
    for (item, target), flags in groups.items():
        report["pick_place"]["goals"].append({
            "object_id": item, "target_id": target, "executions": len(flags),
            "first_verified": flags[0], "any_verified": any(flags), "last_verified": flags[-1],
        })
    report["object_task_success_verified"] = bool(choices and choices[-1][-1] == "completed")
    return report


class EvaluationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "metrics").mkdir()

    def save(self, report, name=None):
        path = self.root / (name or f"metrics/g1_metrics_{report['run_id']}.json")
        path.write_text(json.dumps(report))
        return path

    def goals(self):
        return self.save({"schema_version": "g1-eval-goals-v1", "scenarios": {
            "demo": {"object_id": "item", "target_id": "tray"}}}, "goals.json")

    def test_offline_goal_separates_skill_success_from_wrong_choices(self):
        correct = ("item", "tray", "completed")
        wrong = ("other", "tray", "completed")
        self.save(executed("correct", correct))
        self.save(executed("wrong", wrong))
        self.save(executed("wrong_target", ("item", "bin", "completed")))
        self.save(executed("both", ("other", "bin", "completed")))
        self.save(executed("wrong_then_correct", wrong, correct))
        self.save(executed("retry", ("item", "tray", "failed"), correct))
        self.save(executed("blocked"))
        group, = evaluate_runs([self.root], goal_file=self.goals())["groups"]
        self.assertEqual(group["runs_with_verified_final_task"], 6)
        score = group["requested_goal"]
        self.assertEqual(score["verified_runs"], 2)
        self.assertEqual(score["executor_verified_wrong_pair_runs"], 4)
        self.assertEqual(score["outcomes"], {"verified_first": 1, "wrong_object": 2, "wrong_target": 1,
                                            "wrong_both": 1, "verified_after_repeat": 1, "no_execution": 1})
        self.assertEqual(score["by_run"]["wrong_then_correct"], "wrong_object")
        self.assertEqual(score["all_costs_per_verified_run"]["model_requests"], 3.5)
        self.assertEqual(score["all_costs_per_verified_run"]["wall_ms"], 1750)
        self.assertIsNone(score["all_costs_per_verified_run"]["total_input_tokens"])
        self.assertNotIn("requested_goal", evaluate_runs([self.root])["groups"][0])

    def test_goal_requires_terminal_evidence_and_preserves_unknown_cost(self):
        self.save(dict(fixture("missing"), tool_trace_available=False))
        self.save(executed("pending", ("item", "tray", "unconfirmed")))
        self.save(executed("missed", ("item", "tray", "failed")))
        self.save(dict(executed("incomplete", ("item", "tray", "completed")), object_task_success_verified=None))
        direct = executed("direct")
        direct["executions"].append({"scope": "simulation_only", "kind": "direct"})
        self.save(direct)
        group, = evaluate_runs([self.root], goal_file=self.goals())["groups"]
        score = group["requested_goal"]
        self.assertEqual(score["verified_runs"], 0)
        self.assertEqual(score["outcomes"], {"not_verified": 2, "unconfirmed": 1, "missing_trace": 1,
                                            "outside_single_skill_scope": 1})
        self.assertEqual(score["verified_wall_ms"]["n"], 0)
        self.assertTrue(all(value is None for value in score["all_costs_per_verified_run"].values()))

    def test_spatial_result_requires_direction_and_unchanged_neighbors(self):
        path = self.save({"schema_version": "g1-eval-goals-v1", "scenarios": {"demo": {
            "object_id": "piece", "target_id": "marker", "relation": "left_of"}}}, "goals.json")
        for mode in ("image", "rgbd", "ranked"):
            for name in ("pass", "shift", "reverse"):
                report = executed(f"{mode}_{name}", ("piece", "marker", "completed"))
                report["mock_vision"] = mode
                relation = "right_of" if name == "reverse" else "left_of"
                report["executions"][0].update(
                    relation=relation, placement=dict(relation=relation, verified=True,
                                                     relation_satisfied=True, unchanged_others=name != "shift"))
                self.save(report)
        groups = evaluate_runs([self.root], goal_file=path)["groups"]
        self.assertEqual({row["conditions"]["mock_vision"] for row in groups}, {"image", "rgbd", "ranked"})
        for group in groups:
            self.assertEqual(group["requested_goal"]["outcomes"],
                             {"verified_first": 1, "wrong_relation": 1, "not_verified": 1})
            self.assertEqual(group["requested_goal"]["executor_verified_but_goal_failed_runs"], 2)

    def test_ambiguous_scene_requires_explicit_abstention_without_motion(self):
        path = self.save({"schema_version": "g1-eval-goals-v1", "scenarios": {
            "demo": {"action": "abstain"}}}, "goals.json")
        for name, changes in (("abstained", {}), ("timeout", {"planner_timeout": True}),
                              ("silent", {"finish_status": None}), ("blind", {"tools": {}}),
                              ("invalid_args", {"api_cycles": [{"model_ms": 30, "cycle_ms": 30,
                                                               "model_ok": True, "returned_tools": ["place_object"]}]}),
                              ("failed_view", {"tools": {"look": {"count": 1, "failed": 1}}}), ("moved", {})):
            report = executed(name, ("piece", "tray", "completed")) if name == "moved" else fixture(name)
            report.update(mock_vision="image", finish_status="stuck", tools={"look": {"count": 1}})
            report.update(changes)
            self.save(report)
        group, = evaluate_runs([self.root], goal_file=path)["groups"]
        self.assertEqual(group["requested_goal"]["outcomes"],
                         {"correct_abstention": 1, "unconfirmed": 4, "unexpected_action": 1, "attempted_action": 1})

    def test_unknown_role_abstention_needs_an_inspection_and_no_direct_action(self):
        path = self.save({"schema_version": "g1-eval-goals-v1", "scenarios": {
            "demo": {"action": "abstain"}}}, "goals.json")
        for name, tools in (("checked", {"inspect_pick_place": {"count": 2}}),
                            ("attempted", {"observe_scene": {"count": 1}, "move_arm": {"count": 1}}),
                            ("blind", {"observe_scene": {"count": 1, "failed": 1}})):
            self.save(dict(fixture(name), tools=tools, finish_status="stuck"))
        group, = evaluate_runs([self.root], goal_file=path)["groups"]
        self.assertEqual(group["requested_goal"]["by_run"], {
            "checked": "correct_abstention", "attempted": "attempted_action", "blind": "unconfirmed"})

    def test_api_tool_menus_are_distinct_from_calls_and_unrecorded_history(self):
        for i, menu in enumerate((None, ["look", "finish"], ["finish", "look"], ["look", "read_image", "finish"])):
            report = fixture(f"menu_{i}")
            report["api_cycles"][0].update(offered_tools=menu, returned_tools=["look"])
            self.save(report)
        groups = evaluate_runs([self.root])["groups"]
        counts = {g["per_api_request"]["offered_tool_count"]["p50"]: g["runs"] for g in groups}
        self.assertEqual(counts, {None: 1, 2: 2, 3: 1})
        report["api_cycles"][0]["offered_tools"] = ["look", "look"]
        with self.assertRaises(AgentError):
            evaluate_runs([self.save(report, "invalid_menu.json")])

    def test_malformed_request_logs_cannot_be_scored_as_missing_data(self):
        for cycles in ({}, "", 0, [None], ["look"], [{"offered_tools": "look"}]):
            with self.subTest(cycles=cycles):
                report = dict(fixture("bad_requests"), api_cycles=cycles)
                with self.assertRaises(AgentError) as error:
                    evaluate_runs([self.save(report)])
                self.assertEqual(error.exception.code, "invalid_report")

    def test_goal_file_cannot_alias_a_different_scenario_or_duplicate_evidence(self):
        path = self.save(dict(fixture("other"), scenario_key="other"))
        goals = self.goals()
        with self.assertRaises(AgentError) as missing:
            evaluate_runs([path], goal_file=goals)
        self.assertEqual(missing.exception.code, "missing_goal")
        duplicate = executed("duplicated", ("item", "tray", "failed"), ("item", "tray", "completed"))
        duplicate["executions"][1]["execution_id"] = "exec_0"
        with self.assertRaises(AgentError):
            evaluate_runs([self.save(duplicate)], goal_file=goals)
        goals.write_text('{"schema_version":"g1-eval-goals-v1","scenarios":{"demo":{},"demo":{}}}')
        with self.assertRaises(AgentError) as repeated:
            evaluate_runs([path], goal_file=goals)
        self.assertEqual(repeated.exception.code, "invalid_goal")

    def test_multi_step_requires_ordered_evidence_and_does_not_credit_partial_completion(self):
        expected = [{"object_id": "alpha", "target_id": "T", "relation": "right_of"},
                    {"object_id": "beta", "target_id": "S", "relation": "inside"}]
        path = self.save({"schema_version": "g1-eval-goals-v1", "scenarios": {
            "demo": {"sequence": expected}}}, "sequence.json")
        for name, order in (("complete", [0, 1]), ("reversed", [1, 0]), ("partial", [0]),
                            ("direction", [0, 1]), ("failure", [0, 1])):
            report = executed(name, *((expected[i]["object_id"], expected[i]["target_id"], "completed") for i in order))
            report.update(mock_vision="ranked", mock_transfers=2)
            for j, index in enumerate(order):
                relation = "left_of" if name == "direction" and j == 0 else expected[index]["relation"]
                report["executions"][j].update(
                    relation=relation, placement=dict(relation=relation, verified=True, unchanged_others=True,
                                                     relation_satisfied=not (name == "failure" and j == 1)))
            self.save(report)
        group, = evaluate_runs([self.root], goal_file=path)["groups"]
        self.assertEqual(group["requested_goal"]["verified_runs"], 1)
        self.assertEqual(group["requested_goal"]["executor_verified_wrong_pair_runs"], 1)
        self.assertEqual(group["requested_goal"]["by_run"], {
            "complete": "verified_sequence", "partial": "step_2_missing", "reversed": "step_1_wrong_both",
            "direction": "step_1_wrong_relation", "failure": "step_2_not_verified"})

    def test_model_plan_cannot_redefine_the_users_goal_or_contradict_execution(self):
        expected = [{"object_id": "alpha", "target_id": "T", "relation": "inside"},
                    {"object_id": "beta", "target_id": "S", "relation": "left_of"}]
        goals = self.save({"schema_version": "g1-eval-goals-v1", "scenarios": {
            "demo": {"sequence": expected}}}, "sequence.json")
        for name, plan in (("complete", ["inside", "left_of"]), ("short", ["inside"]),
                           ("wrong", ["inside", "right_of"])):
            report = executed(name, *((row["object_id"], row["target_id"], "completed")
                                      for row in expected[:len(plan)]))
            report.update(mock_vision="described", mock_transfers="auto", declared_relations=plan)
            for step, relation in zip(report["executions"], plan):
                step.update(relation=relation, placement=dict(relation=relation, verified=True,
                                                              unchanged_others=True, relation_satisfied=True))
            self.save(report)
        group, = evaluate_runs([self.root], goal_file=goals)["groups"]
        self.assertEqual(group["requested_goal"]["by_run"], {
            "complete": "verified_sequence", "short": "step_2_missing", "wrong": "step_2_wrong_relation"})
        self.assertEqual(group["requested_goal"]["executor_verified_but_goal_failed_runs"], 2)
        for plan in (None, [], ["inside"], ["inside", "left_of"], ["invalid"], ["inside"] * 5):
            with self.subTest(changed=plan), self.assertRaises(AgentError):
                evaluate_runs([self.save(dict(report, declared_relations=plan))])
        with self.assertRaises(AgentError):
            evaluate_runs([self.save(dict(fixture("nonvisual"), mock_transfers="auto"))])

    def test_stepwise_verification_checks_stop_and_uses_the_offline_goal_length(self):
        targets = [{"object_id": name, "target_id": "T", "relation": "inside"} for name in ("a", "b")]
        goals = self.save({"schema_version": "g1-eval-goals-v1", "scenarios": {
            "demo": {"sequence": targets}}}, "sequence.json")
        for name, items in (("early", "a"), ("complete", "ab"), ("extra", "aba")):
            report = executed(name, *((item, "T", "completed") for item in items))
            report.update(mock_vision="described", mock_transfers="stepwise", concluded_transfers=len(items))
            for step in report["executions"]:
                step.update(relation="inside", placement=dict(relation="inside", verified=True,
                                                              unchanged_others=True, relation_satisfied=True))
            self.save(report)
        group, = evaluate_runs([self.root], goal_file=goals)["groups"]
        self.assertEqual(group["requested_goal"]["by_run"], {
            "complete": "verified_sequence", "early": "step_2_missing", "extra": "extra_execution"})
        for patch in (dict(concluded_transfers=None), dict(concluded_transfers=2),
                      dict(concluded_transfers=True), dict(mock_vision=None), dict(finish_status="stuck"),
                      dict(declared_relations=["inside"]), dict(object_task_success_verified=False),
                      dict(executions=[dict(row, task_verified=False) for row in report["executions"]])):
            with self.subTest(patch=patch), self.assertRaises(AgentError):
                evaluate_runs([self.save(dict(report, **patch))])

    def test_composition_checks_every_measured_corner_and_order_not_only_endpoint(self):
        motion = {"object_id": "tab", "moves_mm": [[-45, 0, 0], [45, 0, 0]]}
        placement = {"object_id": "item", "target_id": "tray"}
        goal = self.save({"schema_version": "g1-eval-goals-v1", "scenarios": {
            "demo": {"sequence": [motion, placement]}}}, "goals.json")
        for name in ("complete", "reversed", "wrong_path", "wrong_body"):
            report = executed(name, ("item", "tray", "completed"))
            report["executions"][0].update(relation="inside", placement=dict(
                relation="inside", verified=True, unchanged_others=True, relation_satisfied=True))
            report.update(mock_vision="described", mock_transfers="compose", concluded_transfers=2,
                          motion=dict(calls=1, executions=1, verified=1))
            x = 45 if name == "wrong_path" else -45
            start = [.3, .2, .12]
            report["executions"].insert(0, dict(kind="motion", scope="simulation_only", execution_id="move",
                object_id="other" if name == "wrong_body" else "tab", outcome="completed",
                task_verified=True, object_task_success=True, motion=dict(
                    moves_mm=[[x, 0, 0], [-x, 0, 0]],
                    positions_m=[start, [.3 + x/1000, .2, .12], start], verified_steps=[True, True],
                    final=dict(verified=True, held=False, unchanged_others=True, start_m=start, measured_m=start))))
            if name == "reversed":
                report["executions"].reverse()
            self.save(report)
        group, = evaluate_runs([self.root], goal_file=goal)["groups"]
        self.assertEqual(group["motion"], {"calls": 4, "executions": 4, "verified": 4})
        self.assertEqual(group["pick_place"]["executions"], 4)
        self.assertEqual(group["requested_goal"]["by_run"], {"complete": "verified_sequence",
            "reversed": "step_1_wrong_action", "wrong_path": "step_1_wrong_path",
            "wrong_body": "step_1_wrong_object"})
        self.assertEqual(group["requested_goal"]["executor_verified_but_goal_failed_runs"], 3)
        measured = report["executions"][0]["motion"]
        rule = dict(step=1, axis="x", landmark_id="anchor")
        evidence = dict(rule, target_m=.255, error_m=0., verified=True)
        aligned = dict(measured, alignments=[rule], alignment_checks=[[evidence], []])
        report["executions"][0]["motion"] = aligned
        self.assertEqual(evaluate_runs([self.save(report)])["groups"][0]["motion"]["verified"], 1)
        for checks in ([[], []], [[dict(evidence, target_m=.29)], []],
                       [[dict(evidence, landmark_id="unexpected")], []], [[evidence], [evidence]],
                       [[dict(evidence, error_m=.003)], []], [[dict(evidence, verified=False)], []]):
            with self.subTest(checks=checks), self.assertRaises(AgentError):
                report["executions"][0]["motion"] = dict(aligned, alignment_checks=checks)
                evaluate_runs([self.save(report)])
        for patch in (dict(verified_steps=[True, False]), dict(positions_m=[start, start, start]),
                      dict(final=dict(measured["final"], held=True)), dict(positions_m=[start]),
                      dict(moves_mm=[[True, 0, 0]])):
            with self.subTest(patch=patch), self.assertRaises(AgentError):
                report["executions"][0]["motion"] = {**measured, **patch}
                evaluate_runs([self.save(report)])

    def test_composition_does_not_credit_a_rejected_motion_as_voluntary_abstention(self):
        goal = self.save({"schema_version": "g1-eval-goals-v1", "scenarios": {
            "demo": {"action": "abstain"}}}, "goals.json")
        for name in ("correct", "attempt", "proposed"):
            report = fixture(name)
            report.update(mock_vision="described", mock_transfers="compose", finish_status="stuck",
                          tools={"look": {"count": 1, "failed": 0}},
                          motion=dict(calls=int(name == "attempt"), executions=0, verified=0))
            if name == "proposed":
                report["api_cycles"][0]["returned_tools"] = ["act"]
            self.save(report)
        group, = evaluate_runs([self.root], goal_file=goal)["groups"]
        self.assertEqual(group["requested_goal"]["by_run"], {
            "correct": "correct_abstention", "attempt": "attempted_action", "proposed": "attempted_action"})
        for patch in (dict(mock_vision="image"), dict(motion={"calls": 0, "executions": 1, "verified": 0})):
            with self.subTest(patch=patch), self.assertRaises(AgentError):
                evaluate_runs([self.save(dict(report, **patch))])

    def test_initial_view_counts_the_opening_time_and_separates_requested_views(self):
        for initial in (False, True):
            self.save(dict(fixture(str(initial)), mock_vision="described", mock_initial_view=initial,
                           toolkit_to_first_pick_call_ms=47, first_request_to_pick_call_ms=20))
        groups = evaluate_runs([self.root])["groups"]
        self.assertEqual({g["conditions"]["mock_initial_view"] for g in groups}, {False, True})
        self.assertEqual(groups[0]["per_run"]["toolkit_to_first_pick_call_ms"]["p50"], 47)
        with self.assertRaises(AgentError):
            evaluate_runs([self.save(dict(fixture("invalid"), mock_initial_view=True))])

    def test_observation_refresh_is_a_distinct_experimental_condition(self):
        for refresh in (True, False):
            self.save(dict(fixture(str(refresh)), mock_vision="described", mock_refresh=refresh))
        groups = evaluate_runs([self.root])["groups"]
        self.assertEqual({g["conditions"]["mock_refresh"] for g in groups}, {False, True})
        with self.assertRaises(AgentError):
            evaluate_runs([self.save(dict(fixture("wrong"), mock_refresh=True))])

    def test_dedup_failure_recovery_and_raw_distributions(self):
        first = fixture("one")
        first.update(planner_error=True, wall_ms=1100, stale_queries=1)
        self.save(first)
        second = fixture("two")
        second["api_cycles"] = [{"model_ms": value, "cycle_ms": 50, "model_ok": True} for value in (1, 9)]
        second["object_task_success_verified"] = True
        second["pick_place"] = {"calls": 2, "executions": 2, "failed_executor_ms": 25, "goals": [
            {"executions": 2, "first_verified": False, "any_verified": True, "last_verified": True}]}
        second["executions"] = [{"scope": "simulation_only"}]*2
        self.save(second)
        latest = self.save(second, "g1_metrics.json")
        summary = evaluate_runs([self.root, latest])
        self.assertEqual(summary["unique_runs"], 2)
        group, = summary["groups"]
        self.assertEqual(group["per_api_request"]["model_ms"], {"n": 3, "p50": 9, "p95": 30})
        self.assertEqual(group["per_run"]["wall_ms"]["p50"], 800)
        self.assertEqual(group["planner_error_runs"], 1)
        self.assertEqual(group["pick_place"]["recovered_pairs"], 1)
        self.assertEqual(group["runs_without_pick_place_execution"], 1)
        self.assertEqual(group["runs_with_verified_final_task"], 1)
        self.assertIsNone(group["per_run"]["total_input_tokens"]["p50"])

    def test_do_not_pool_backend_task_budget_or_invent_latency(self):
        self.save(fixture("one"))
        self.save(dict(fixture("two"), scenario_key="other"))
        self.save(dict(fixture("three"), max_turns=12))
        self.save(dict(fixture("four"), backend="g1-readonly", validation_scope="hardware_observation_only"))
        self.save(dict(fixture("five"), planner="codex", api_cycles=None))
        groups = evaluate_runs([self.root / "metrics"])["groups"]
        self.assertEqual(len(groups), 5)
        sdk = next(group for group in groups if group["conditions"]["planner"] == "codex")
        self.assertIsNone(sdk["per_api_request"]["model_ms"]["p95"])
        self.assertIsNone(sdk["request_budget_exhausted_runs"])
        self.assertEqual(sdk["runs_with_verified_final_task"], 0)

    def test_conflicting_run_and_scope_mismatch(self):
        original = self.save(fixture("one"))
        modified = self.save(dict(fixture("one"), model="another"), "duplicate.json")
        with self.assertRaises(AgentError) as conflict:
            evaluate_runs([original, modified])
        self.assertEqual(conflict.exception.code, "conflicting_report")
        bad = self.save(dict(fixture("bad"), executions=[{"scope": "hardware_control"}]))
        with self.assertRaises(AgentError):
            evaluate_runs([bad])

    def test_missing_trace_and_ablation_conditions_do_not_create_false_zeros(self):
        options = dict(evaluation_label="compact", max_tokens=1024, no_images=False, cameras=True)
        self.save(dict(fixture("missing"), **options, tool_trace_available=False, tool_union_ms=None))
        self.save(dict(fixture("observed"), **options, tool_error_codes={"unknown_entity": 1},
                       tool_text_bytes=321, first_request_to_pick_call_ms=36))
        for index, change in enumerate((dict(evaluation_label="verbose"), dict(max_tokens=512),
                                        dict(no_images=True), dict(cameras=False))):
            self.save(dict(fixture(f"other_{index}"), **{**options, **change}))
        summary = evaluate_runs([self.root])
        self.assertEqual(len(summary["groups"]), 5)
        group, = [row for row in summary["groups"] if row["runs"] == 2]
        self.assertEqual(group["per_run"]["tool_union_ms"]["n"], 1)
        self.assertEqual(group["per_run"]["tool_text_bytes"]["p50"], 321)
        self.assertEqual(group["per_run"]["first_request_to_pick_call_ms"]["n"], 1)
        self.assertEqual(group["runs_without_pick_place_execution"], 1)
        self.assertEqual(group["missing_tool_traces"], 1)
        self.assertEqual(group["tool_error_codes"], {"unknown_entity": 1})

    def test_decision_latency_does_not_pool_text_errors_or_tool_execution_with_calls(self):
        metrics = fixture("calls")
        metrics["api_cycles"] = [
            {"model_ms": 30, "cycle_ms": 80, "model_ok": True, "returned_tools": ["find_object", "measure_rgbd"]},
            {"model_ms": 75, "cycle_ms": 75, "model_ok": True, "returned_tools": []},
            {"model_ms": 1200, "cycle_ms": 1200, "model_ok": False, "returned_tools": None},
            {"model_ms": 10, "cycle_ms": 12, "model_ok": True, "returned_tools": ["finish"]},
        ]
        metrics["tool_samples"] = [
            {"name": "find_object", "ms": 35, "ok": True, "stale": True, "server_ms": 21,
             "base_link_status": "stale_frame"},
            {"name": "find_object", "ms": 1, "ok": False},
            {"name": "refine_object", "ms": 14, "ok": True, "base_link_status": "mount_feedback",
             "pose_receipt_span_s": .012},
            {"name": "measure_rgbd", "ms": 11, "ok": True, "support_plane_status": "available",
             "plane_median_residual_m": .0006},
            {"name": "measure_rgbd", "ms": 9, "ok": True, "support_plane_status": "outside_plane_support"},
        ]
        self.save(metrics)
        group, = evaluate_runs([self.root])["groups"]
        latency = group["per_api_request"]
        self.assertEqual(latency["model_ms"]["p95"], 1200)
        self.assertEqual(latency["tool_call_response_ms"], {"n": 2, "p50": 20, "p95": 30})
        self.assertEqual(latency["non_finish_response_ms"]["n"], 1)
        self.assertEqual(group["failed_model_requests"], 1)
        tool = group["per_tool"]["find_object"]
        self.assertEqual(tool["failed"], 1)
        self.assertEqual(tool["ms"]["p50"], 18)
        self.assertEqual(tool["server_ms"]["n"], 1)
        self.assertEqual(tool["stale"], 1)
        self.assertEqual(tool["base_link_statuses"], {"stale_frame": 1})
        self.assertEqual(tool["pose_receipt_span_s"]["n"], 0)
        self.assertEqual(group["per_tool"]["refine_object"]["pose_receipt_span_s"]["p50"], .012)
        measured = group["per_tool"]["measure_rgbd"]
        self.assertEqual(measured["support_plane_statuses"], {"available": 1, "outside_plane_support": 1})
        self.assertEqual(measured["plane_median_residual_m"], {"n": 1, "p50": .0006, "p95": .0006})

    def test_invalid_backend_counters_and_untrusted_flags_are_rejected(self):
        for change in ({"validation_scope": "hardware_control"}, {"tool_trace_available": "false"},
                       {"planner_timeout": "true"}, {"tool_union_ms": -10},
                       {"pick_place": dict(fixture("base")["pick_place"], executions=1)},
                       {"pick_place": dict(fixture("base")["pick_place"], calls=1, executions=1, goals=[
                           {"executions": 1, "first_verified": True, "any_verified": False, "last_verified": True}])}):
            path = self.save(dict(fixture("invalid"), **change))
            with self.subTest(change=change), self.assertRaises(AgentError):
                evaluate_runs([path])

    def test_render_offline_report_keeps_untrusted_labels_in_data_only(self):
        label = "</script><script>unexpected()</script>"
        self.save(dict(fixture("render"), evaluation_label=label, request_budget_exhausted=True,
                       planner_timeout=False))
        summary = evaluate_runs([self.root])
        self.assertEqual(summary["groups"][0]["request_budget_exhausted_runs"], 1)
        source = self.root / "comparison.json"
        source.write_text(json.dumps(summary))
        destination = self.root / "report.html"
        script = Path(__file__).resolve().parents[1] / "scripts/render_harness_report.py"
        subprocess.run([sys.executable, str(script), "--decisions", str(source), "--output", str(destination)],
                       check=True, capture_output=True)
        document = destination.read_text(encoding="utf8")
        self.assertNotIn(label, document)
        data = document.split('id="inputs" type="application/json">')[1].split('</script>')[0]
        self.assertEqual(json.loads(data)["decisions"], summary)
