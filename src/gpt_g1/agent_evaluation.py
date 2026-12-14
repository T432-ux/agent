"""Offline comparison of G1 planner reports. Never infer object success from prose."""
from __future__ import annotations

from collections import Counter
import json
import math
from pathlib import Path
from statistics import median

from .agent_contracts import (AgentError, AxisAlignment, METRIC_MOCK_VIEWS, MOCK_VIEWS, MotionRequest, PLACEMENT_RELATIONS, SURFACE_ORDERS,
                              digest, fields, identifier)
from .agent_placement import TOLERANCE_M


CONDITIONS = ("scenario_key", "backend", "validation_scope", "planner", "model", "reasoning_effort",
              "max_turns", "timeout_s", "interactive", "rgbd", "sam3")
EXPERIMENT_OPTIONS = ("evaluation_label", "max_tokens", "no_images", "cameras", "tool_image_budget", "mock_fault")
VERIFIED_GOALS = frozenset(("verified_first", "verified_after_repeat", "correct_abstention", "verified_sequence"))


def _distribution(values):
    ordered = [value for value in values if value is not None]
    if any(type(value) not in (float, int) or not math.isfinite(value) or value < 0 for value in ordered):
        raise AgentError("invalid_report", "Expected finite non-negative samples")
    ordered.sort()
    return {"n": len(ordered), "p50": round(median(ordered), 6) if ordered else None,
            "p95": ordered[math.ceil(.95*len(ordered))-1] if ordered else None}


def _optional_count(reports, field):
    flags = [row[field] for row in reports if row.get(field) is not None]
    if any(type(value) is not bool for value in flags):
        raise AgentError("invalid_report", f"Expected boolean {field}")
    return sum(flags) if flags else None


def _validate_report(report):
    for field in ("tool_trace_available", "planner_error", "rgbd", "sam3", "interactive"):
        if type(report[field]) is not bool:
            raise AgentError("invalid_report", f"Expected boolean {field}")
    scope = report["validation_scope"]
    vision = report.get("mock_vision")
    if vision is not None and (vision not in MOCK_VIEWS or report["backend"] != "mock"):
        raise AgentError("invalid_report", "Mock observation mode requires a simulated backend")
    refresh = report.get("mock_refresh", False)
    if type(refresh) is not bool or (refresh and not vision):
        raise AgentError("invalid_report", "Automatic refresh requires a visual mock session")
    initial = report.get("mock_initial_view", False)
    if type(initial) is not bool or (initial and (not vision or report["planner"] != "api" or report["interactive"])):
        raise AgentError("invalid_report", "Initial observation needs a non-interactive visual mock API session")
    transfers = report.get("mock_transfers", 1)
    inferred = transfers == "auto"
    stepwise = transfers in ("stepwise", "compose")
    if transfers == "compose":
        if vision != "described" or scope != "simulation_only":
            raise AgentError("invalid_report", "Composition requires a described simulation")
        counters = report["motion"]
        motion = [row for row in report["executions"] if row["kind"] == "motion"]
        counts = [counters[name] for name in ("calls", "executions", "verified")]
        if (any(type(v) is not int or v < 0 for v in counts) or not counts[0] >= counts[1] >= counts[2]
                or counts[1] != len(motion) or counts[2] != sum(_motion_confirmed(row) for row in motion)
                or any(row["kind"] not in ("motion", "pick_place") for row in report["executions"])):
            raise AgentError("invalid_report", "Motion counters disagree with execution evidence")
    elif any(row.get("kind") == "motion" for row in report["executions"]):
        raise AgentError("invalid_report", "Motion evidence outside a composed simulation")
    fixed = type(transfers) is int and 1 <= transfers <= 4
    if not (fixed or inferred or stepwise) or (transfers != 1 and not vision):
        raise AgentError("invalid_report", "Unknown transfer count for this session")
    declared = report.get("declared_relations")
    if declared is not None:
        if (not inferred or not isinstance(declared, list) or not 1 <= len(declared) <= 4
                or any(relation not in PLACEMENT_RELATIONS for relation in declared)):
            raise AgentError("invalid_report", "Invalid model-declared placement sequence")
    if inferred:
        actions = report["executions"]
        if (len(actions) > len(declared or []) or
                any(row.get("relation") != declared[index] for index, row in enumerate(actions)) or
                (report["object_task_success_verified"] is True and (not actions or len(actions) != len(declared)))):
            raise AgentError("invalid_report", "Executed steps disagree with the declared plan")
    concluded = report.get("concluded_transfers")
    if concluded is not None and (
            not stepwise or type(concluded) is not int or not 1 <= concluded <= 4 or
            concluded != len(report["executions"]) or report["finish_status"] != "success" or
            any(not _motion_confirmed(row) if row.get("kind") == "motion" else
                row.get("relation") not in PLACEMENT_RELATIONS or not _confirmed(row, row, require_geometry=True)
                for row in report["executions"])):
        raise AgentError("invalid_report", "End of sequence disagrees with the execution trace")
    if stepwise and (len(report["executions"]) > 4 or
                     (report["object_task_success_verified"] is True) != (concluded is not None)):
        raise AgentError("invalid_report", "Stepwise verification requires a bounded, completed sequence")
    for name in ("mock_source_order", "mock_target_order"):
        order = report.get(name)
        if order is not None and (order not in SURFACE_ORDERS or vision not in METRIC_MOCK_VIEWS):
            raise AgentError("invalid_report", "Invalid visual tie breaker")
    if report["tool_trace_available"]:
        supported = {"mock": {"simulation_only"},
                     "g1-readonly": {"hardware_observation_only", "fake_transport"},
                     "g1-control": {"hardware_control", "fake_transport"}}
        if scope not in supported.get(report["backend"], set()):
            raise AgentError("invalid_report", "Backend and session scope disagree")
    if any(row["scope"] != scope for row in report["executions"]):
        raise AgentError("invalid_report", "Execution scope does not match the session")
    cycles = report["api_cycles"]
    if cycles is not None and not isinstance(cycles, list):
        raise AgentError("invalid_report", "Expected a list of API requests or null")
    for cycle in cycles or []:
        if not isinstance(cycle, dict):
            raise AgentError("invalid_report", "Expected an API request record")
        for field in ("offered_tools", "returned_tools"):
            names = cycle.get(field)
            if names is not None and (not isinstance(names, list) or
                                      any(not isinstance(name, str) or not name for name in names)):
                raise AgentError("invalid_report", "Invalid tool names in an API request")
        offered = cycle.get("offered_tools")
        if offered is not None and len(set(offered)) != len(offered):
            raise AgentError("invalid_report", "Duplicate tool name in an API request")
    pick = report["pick_place"]
    counts = [pick["calls"], pick["executions"], pick.get("unconfirmed", 0)]
    if any(type(value) is not int or value < 0 for value in counts):
        raise AgentError("invalid_report", "Invalid pick/place counters")
    if not counts[0] >= counts[1] >= counts[2]:
        raise AgentError("invalid_report", "Invalid execution and tool counts")
    attempts = [goal["executions"] for goal in pick["goals"]]
    if any(type(value) is not int or value < 1 for value in attempts) or sum(attempts) != pick["executions"]:
        raise AgentError("invalid_report", "Per-goal attempts disagree with the number of executions")
    if any((goal["first_verified"] or goal["last_verified"]) and not goal["any_verified"] for goal in pick["goals"]):
        raise AgentError("invalid_report", "Contradictory verification flags")


def _tool_distributions(reports):
    grouped = {}
    for report in reports:
        for row in report.get("tool_samples") or []:
            grouped.setdefault(row["name"], []).append(row)
    result = {}
    for name, calls in sorted(grouped.items()):
        result[name] = {
            "calls": len(calls),
            "failed": sum(not call["ok"] for call in calls),
            "stale": sum(call.get("stale") is True for call in calls),
            **{key: _distribution(call.get(key) for call in calls)
               for key in ("ms", "text_bytes", "image_bytes", "server_ms", "segmentation_ms", "receipt_age_s")},
        }
        previews = [call for call in calls if call.get("base_link_status") is not None]
        if previews:
            result[name]["base_link_statuses"] = dict(Counter(row["base_link_status"] for row in previews))
            result[name]["pose_receipt_span_s"] = _distribution(row.get("pose_receipt_span_s") for row in previews)
        planes = [call for call in calls if call.get("support_plane_status") is not None]
        if planes:
            result[name]["support_plane_statuses"] = dict(Counter(row["support_plane_status"] for row in planes))
            result[name]["plane_median_residual_m"] = _distribution(row.get("plane_median_residual_m") for row in planes)
    return result


def _group(conditions, reports):
    cycles = [cycle for report in reports for cycle in report["api_cycles"] or []]
    traced = [report for report in reports if report["tool_trace_available"]]
    roles = [goal for report in traced for goal in report["pick_place"]["goals"]]
    goals = Counter()
    for goal in roles:
        if not all(type(goal[key]) is bool for key in ("first_verified", "any_verified", "last_verified")):
            raise AgentError("invalid_report", "Invalid verification flags")
        goals["first_verified"] += goal["first_verified"]
        goals["any_verified"] += goal["any_verified"]
        goals["last_verified"] += goal["last_verified"]
        goals["repeated"] += goal["executions"] > 1
        goals["recovered"] += not goal["first_verified"] and goal["any_verified"]
    counts, errors = Counter(), Counter()
    for report in traced:
        counts.update(report["search_statuses"])
        errors.update(report.get("tool_error_codes", {}))
    metrics = ("wall_ms", "tool_union_ms", "unattributed_ms", "toolkit_to_first_request_ms",
               "first_request_to_pick_call_ms", "first_request_to_action_ms", "toolkit_to_first_pick_call_ms",
               "tool_text_bytes", "tool_image_bytes")
    timings = [row for report in traced for row in report["executions"]]
    return {
        "conditions": conditions,
        "runs": len(reports),
        "planner_error_runs": sum(report["planner_error"] for report in reports),
        "request_budget_exhausted_runs": _optional_count(reports, "request_budget_exhausted"),
        "planner_timeout_runs": _optional_count(reports, "planner_timeout"),
        "missing_tool_traces": sum(not report["tool_trace_available"] for report in reports),
        "runs_without_pick_place_execution": sum(not report["pick_place"]["executions"] for report in traced),
        "runs_with_verified_final_task": sum(report["object_task_success_verified"] is True for report in reports),
        "finish_statuses": dict(Counter(report.get("finish_status") or "missing" for report in reports)),
        **({"motion": {key: sum(row["motion"][key] for row in traced)
                       for key in ("calls", "executions", "verified")}}
           if conditions.get("mock_transfers") == "compose" else {}),
        "pick_place": {
            "calls": sum(report["pick_place"]["calls"] for report in traced),
            "executions": sum(report["pick_place"]["executions"] for report in traced),
            "unconfirmed": sum(report["pick_place"].get("unconfirmed", 0) for report in traced),
            "executed_run_goal_pairs": len(roles),
            "first_verified": goals["first_verified"], "any_verified": goals["any_verified"],
            "last_verified": goals["last_verified"], "repeated_pairs": goals["repeated"],
            "recovered_pairs": goals["recovered"],
            "failed_executor_ms": round(sum(report["pick_place"]["failed_executor_ms"] for report in traced), 3),
        },
        "per_run": {**{key: _distribution(report.get(key) for report in reports) for key in metrics},
                    **{key: _distribution(report["usage"].get(key) for report in reports)
                       for key in ("turns_used", "tool_calls", "total_input_tokens", "total_output_tokens")}},
        "per_api_request": {
            "offered_tool_count": _distribution(len(cycle["offered_tools"]) for cycle in cycles
                                                if cycle.get("offered_tools") is not None),
            "model_ms": _distribution(cycle["model_ms"] for cycle in cycles),
            "cycle_ms": _distribution(cycle["cycle_ms"] for cycle in cycles),
            "tool_images_in_context": _distribution(cycle.get("tool_images_in_context") for cycle in cycles),
            "tool_image_bytes_in_context": _distribution(cycle.get("tool_image_bytes_in_context") for cycle in cycles),
            "omitted_tool_images": _distribution(cycle.get("omitted_tool_images") for cycle in cycles),
            "tool_call_response_ms": _distribution(
                cycle["model_ms"] for cycle in cycles if cycle["model_ok"] and cycle.get("returned_tools")
            ),
            "non_finish_response_ms": _distribution(
                cycle["model_ms"] for cycle in cycles
                if cycle["model_ok"] and any(name != "finish" for name in cycle.get("returned_tools") or [])
            ),
        },
        "per_tool": _tool_distributions(traced),
        "per_execution": {key: _distribution(row.get(key) for row in timings)
                          for key in ("queue_ms", "first_command_ms", "executor_ms", "command_count", "verification_pending")},
        "interrupted_stages": dict(Counter(row["interrupted_stage"] for row in timings if row.get("interrupted_stage"))),
        "execution_errors": dict(Counter(row["error_code"] for row in timings if row.get("error_code"))),
        "tool_error_codes": dict(errors),
        "failed_model_requests": sum(not cycle["model_ok"] for cycle in cycles) if cycles else None,
        "search_statuses": dict(counts),
        "stale_queries": sum(report["stale_queries"] for report in traced),
        **({"visual_captures": {field: sum(row["visual_captures"][field] for row in traced
                                            if row.get("visual_captures"))
                                for field in ("count", "retries", "stale", "failed")}}
           if any(row.get("visual_captures") for row in traced) else {}),
        "region_failures": sum(report["region_failures"] for report in traced),
    }


def _check_step(expected):
    if isinstance(expected, dict) and "moves_mm" in expected:
        fields(expected, {"object_id", "moves_mm"})
        _validate_moves(expected["object_id"], expected["moves_mm"], "invalid_goal")
        return
    fields(expected, {"object_id", "target_id"}, {"relation"})
    if expected.get("relation", "inside") not in PLACEMENT_RELATIONS:
        raise AgentError("invalid_goal", "Unknown placement relation")
    for name, value in expected.items():
        identifier(value, name)
    if expected["object_id"] == expected["target_id"]:
        raise AgentError("invalid_goal", "An object and its destination must be distinct")


def _read_goals(path):
    def distinct(pairs):
        result = dict(pairs)
        if len(pairs) != len(result):
            raise AgentError("invalid_goal", "Duplicate scenario or role in goal annotations")
        return result

    data = json.loads(path.read_text(encoding="utf8"), object_pairs_hook=distinct)
    fields(data, {"schema_version", "scenarios"})
    goals = data["scenarios"]
    if data["schema_version"] != "g1-eval-goals-v1" or not isinstance(goals, dict) or not goals:
        raise AgentError("invalid_goal", "Expected g1-eval-goals-v1 with at least one scenario")
    for scenario, expected in goals.items():
        identifier(scenario, "scenario_key")
        if expected == {"action": "abstain"}:
            continue
        if isinstance(expected, dict) and "sequence" in expected:
            fields(expected, {"sequence"})
            sequence = expected["sequence"]
            if not isinstance(sequence, list) or not 2 <= len(sequence) <= 4:
                raise AgentError("invalid_goal", "A sequence requires 2-4 ordered actions")
            for step in sequence:
                _check_step(step)
        else:
            _check_step(expected)
    return goals


def _validate_moves(object_id, moves, code):
    if not isinstance(moves, list) or not all(isinstance(d, list) for d in moves):
        raise AgentError(code, "Expected XYZ increments in integer mm")
    try:
        MotionRequest(object_id, "offline", tuple(tuple(d) for d in moves))
    except AgentError as exc:
        raise AgentError(code, str(exc)) from exc


def _xyz(point):
    return (isinstance(point, list) and len(point) == 3 and
            all(type(x) in (float, int) and math.isfinite(x) for x in point))


def _matches_path(positions, moves):
    """Test every observed corner against the cumulative displacement, including return paths."""
    if (not isinstance(positions, list) or len(positions) != len(moves)+1
            or not all(_xyz(point) for point in positions)):
        return False
    expected = positions[0]
    for delta, previous, actual in zip(moves, positions, positions[1:]):
        expected = [x + d/1000 for x, d in zip(expected, delta)]
        if (math.dist(expected, actual) > TOLERANCE_M + 1e-10
                or any(d and (b-a)*d <= 0 for d, a, b in zip(delta, previous, actual))):
            return False
    return True


def _matches_motion(evidence, moves):
    positions = evidence.get("positions_m")
    final = evidence.get("final") or {}
    return (_matches_path(positions, moves) and _xyz(final.get("measured_m"))
            and _matches_path([*positions[:-1], final["measured_m"]], moves))


def _alignments_confirmed(source, evidence):
    """Recompute each active axis error rather than trusting the executor's verified flag."""
    rules = evidence.get("alignments", [])
    checks = evidence.get("alignment_checks", [])
    final = evidence["final"]
    if not rules:
        return not checks and not final.get("alignments")
    moves = evidence["moves_mm"]
    if not isinstance(rules, list) or not isinstance(checks, list) or len(checks) != len(moves):
        return False
    try:
        MotionRequest(source, "offline", tuple(map(tuple, moves)), tuple(AxisAlignment(**r) for r in rules))
    except (TypeError, AgentError):
        return False
    targets = {}
    positions = [*evidence["positions_m"][1:], final["measured_m"]]
    for index, (pos, rows) in enumerate(zip(positions, [*checks, final.get("alignments", [])]), 1):
        step = min(index, len(moves))
        active = [r for r in rules if r["step"] <= step and
                  not any(delta["xy".index(r["axis"])] for delta in moves[r["step"]:step])]
        if not isinstance(rows, list) or len(rows) != len(active):
            return False
        for rule, row in zip(active, rows):
            if (not isinstance(row, dict) or row.get("verified") is not True
                    or any(row.get(k) != v for k, v in rule.items())):
                return False
            target, residual = row.get("target_m"), row.get("error_m")
            key = (rule["landmark_id"], rule["axis"])
            if (any(type(v) not in (int, float) or not math.isfinite(v) for v in (target, residual))
                    or targets.setdefault(key, target) != target):
                return False
            error = abs(pos["xy".index(rule["axis"])] - target)
            if error > TOLERANCE_M + 1e-10 or abs(error - residual) > 1e-10:
                return False
    return True


def _motion_confirmed(row):
    if not _confirmed(row, row, require_geometry=False):
        return False
    evidence = row.get("motion") or {}
    moves, positions = evidence.get("moves_mm"), evidence.get("positions_m")
    _validate_moves(row["object_id"], moves, "invalid_report")
    flags, final = evidence.get("verified_steps"), evidence.get("final") or {}
    return (isinstance(flags, list) and len(flags) == len(moves) and all(flag is True for flag in flags)
            and _matches_motion(evidence, moves) and final.get("verified") is True
            and final.get("unchanged_others") is True and final.get("held") is False
            and final.get("start_m") == positions[0] and _alignments_confirmed(row["object_id"], evidence))


def _confirmed(row, expected, *, require_geometry):
    if not (row["outcome"] == "completed" and row["task_verified"] is True
            and row["object_task_success"] is True):
        return False
    if not require_geometry:
        return True
    evidence = row.get("placement") or {}
    return (evidence.get("relation") == expected.get("relation", "inside") and
            all(evidence.get(k) is True for k in ("verified", "unchanged_others", "relation_satisfied")))


def _selection_error(rows, expected):
    if "moves_mm" in expected:
        if any(row.get("kind") != "motion" for row in rows):
            return "wrong_action"
        if any(row.get("object_id") != expected["object_id"] for row in rows):
            return "wrong_object"
        for row in rows:
            if not _motion_confirmed(row):
                return "not_verified"
            if not _matches_motion(row["motion"], expected["moves_mm"]):
                return "wrong_path"
        return None
    if any(row.get("kind") == "motion" for row in rows):
        return "wrong_action"
    identities = ("object_id", "target_id")
    if any(row.get(key) is None for row in rows for key in identities):
        return "missing_binding"
    wrong = {key for row in rows for key in identities if row[key] != expected[key]}
    if wrong:
        return "wrong_both" if len(wrong) == 2 else "wrong_object" if "object_id" in wrong else "wrong_target"
    if any(row.get("relation", "inside") != expected.get("relation", "inside") for row in rows):
        return "wrong_relation"
    return None


def _sequence_result(report, attempts, sequence):
    if not report.get("mock_vision") or report.get("mock_transfers") not in (len(sequence), "auto", "stepwise", "compose"):
        raise AgentError("invalid_goal", "The order annotation must match the visual transfer count")
    if len(attempts) > len(sequence):
        return "extra_execution"
    for index, expected in enumerate(sequence, 1):
        if index > len(attempts):
            return f"step_{index}_missing"
        row = attempts[index-1]
        error = _selection_error([row], expected)
        if error:
            return f"step_{index}_{error}"
        if "moves_mm" not in expected and not _confirmed(row, expected, require_geometry=True):
            return f"step_{index}_not_verified"
    return "verified_sequence" if report["object_task_success_verified"] is True else "not_verified"


def _score_goal(report, expected):
    """Score the requested operation independently of agent claims and skill-level success."""
    if not report["tool_trace_available"]:
        return "missing_trace"
    attempts = [row for row in report["executions"] if row["kind"] == "pick_place"]
    if len(attempts) != report["pick_place"]["executions"]:
        raise AgentError("invalid_report", "Missing or extra pick/place execution evidence")
    if report.get("mock_transfers") == "compose":
        attempts = report["executions"]
    elif any("moves_mm" in step for step in expected.get("sequence", [expected])):
        raise AgentError("invalid_goal", "Relative motion goals require compose")
    if len({row["execution_id"] for row in attempts}) != len(attempts):
        raise AgentError("invalid_report", "Duplicate execution ID in a run")
    if len(attempts) != len(report["executions"]):
        return "outside_single_skill_scope"
    if "sequence" in expected:
        return _sequence_result(report, attempts, expected["sequence"])
    if report.get("mock_transfers", 1) not in (1, "auto", "stepwise", "compose"):
        raise AgentError("invalid_goal", "A multi-transfer task needs an ordered goal")
    if expected.get("action") == "abstain":
        if attempts:
            return "unexpected_action"
        motion_tools = {"place_object", "run_pick_place", "act", "move_arm", "move_arm_joints",
                        "set_gripper", "resume_motion"}
        proposed = any(name in motion_tools for cycle in report["api_cycles"] or []
                       for name in cycle.get("returned_tools") or [])
        tools = report.get("tools", {})
        attempted = any(tools.get(name, {}).get("count", 0) for name in motion_tools)
        if report["pick_place"]["calls"] or report.get("motion", {}).get("calls") or proposed or attempted:
            if report.get("tool_error_codes", {}).get("ambiguous_selection", 0) > 0:
                return "blocked_ambiguous"
            return "attempted_action"
        reads = ("look",) if report.get("mock_vision") else ("inspect_pick_place", "observe_scene")
        observed = any(tools.get(name, {}).get("count", 0) > tools.get(name, {}).get("failed", 0) for name in reads)
        if (report["finish_status"] == "stuck" and not report["planner_error"]
                and not report.get("planner_timeout") and not report.get("request_budget_exhausted")
                and observed):
            return "correct_abstention"
        return "unconfirmed"
    if not attempts:
        return "no_execution"
    if report.get("mock_transfers") in ("auto", "stepwise", "compose") and len(attempts) > 1:
        return "extra_execution"
    error = _selection_error(attempts, expected)
    if error:
        return error
    if any(row["outcome"] == "unconfirmed" for row in attempts):
        return "unconfirmed"
    last = attempts[-1]
    if (report["object_task_success_verified"] is not True
            or ("moves_mm" not in expected and
                not _confirmed(last, expected, require_geometry=bool(report.get("mock_vision"))))):
        return "not_verified"
    return "verified_first" if len(attempts) == 1 else "verified_after_repeat"


def _requested_goal(conditions, reports, goals):
    expected = goals.get(conditions["scenario_key"])
    if expected is None:
        raise AgentError("missing_goal", f"No offline goal for scenario {conditions['scenario_key']}")
    outcomes = {row["run_id"]: _score_goal(row, expected) for row in reports}
    verified = [row for row in reports if outcomes[row["run_id"]] in VERIFIED_GOALS]
    counts = Counter(outcomes.values())
    costs = {}
    samples = {
        "model_requests": [len(row["api_cycles"]) if row["api_cycles"] is not None else None for row in reports],
        "wall_ms": [row.get("wall_ms") for row in reports],
        **{key: [row["usage"].get(key) for row in reports] for key in ("total_input_tokens", "total_output_tokens")},
    }
    for key, values in samples.items():
        costs[key] = round(sum(values)/len(verified), 6) if verified and None not in values else None
    return {
        "expected": expected, "runs": len(reports), "verified_runs": len(verified),
        "outcomes": dict(counts), "by_run": outcomes,
        "executor_verified_wrong_pair_runs": sum(
            row["object_task_success_verified"] is True and outcomes[row["run_id"]].endswith(
                ("wrong_both", "wrong_object", "wrong_target"))
            for row in reports
        ),
        "executor_verified_but_goal_failed_runs": sum(
            row["object_task_success_verified"] is True and outcomes[row["run_id"]] not in VERIFIED_GOALS
            for row in reports
        ),
        "verified_wall_ms": _distribution(row.get("wall_ms") for row in verified),
        "all_costs_per_verified_run": costs,
    }


def evaluate_runs(paths: list[Path], *, goal_file: Path | None = None) -> dict:
    """Accept individual metrics files or a run's metrics archive directory."""
    goals = _read_goals(goal_file) if goal_file is not None else None
    seen, groups = {}, {}
    for path in paths:
        if path.is_dir():
            archive = path / "metrics" if (path / "metrics").is_dir() else path
            files = sorted(archive.glob("g1_metrics_*.json")) or [path / "g1_metrics.json"]
        else:
            files = [path]
        for source in files:
            report = json.loads(source.read_text(encoding="utf8"))
            if not isinstance(report, dict) or report.get("schema_version") != "g1-metrics-v1":
                raise AgentError("invalid_report", f"Expected a g1-metrics-v1 report: {source}")
            run_id = identifier(report.get("run_id"), "run_id")
            try:
                fingerprint = digest(report)
                if run_id in seen:
                    if seen[run_id] != fingerprint:
                        raise AgentError("conflicting_report", "Different reports share a run ID")
                    continue
                seen[run_id] = fingerprint
                conditions = {key: report[key] for key in CONDITIONS}
                conditions.update({key: report.get(key) for key in EXPERIMENT_OPTIONS})
                if report.get("mock_vision") is not None:
                    conditions["mock_vision"] = report["mock_vision"]
                    conditions["mock_transfers"] = report.get("mock_transfers", 1)
                    conditions["mock_refresh"] = report.get("mock_refresh", False)
                    conditions["mock_initial_view"] = report.get("mock_initial_view", False)
                    for field in ("mock_source_order", "mock_target_order"):
                        conditions[field] = report.get(field)
                _validate_report(report)
                menus = sorted({tuple(sorted(c["offered_tools"])) for c in report["api_cycles"] or []
                                if c.get("offered_tools") is not None})
                if menus:
                    conditions["offered_tool_menus"] = [list(menu) for menu in menus]
                groups.setdefault(digest(conditions), (conditions, []))[1].append(report)
            except AgentError:
                raise
            except (TypeError, ValueError, KeyError) as exc:
                raise AgentError("invalid_report", f"Invalid report: {source}") from exc
    if not seen:
        raise AgentError("invalid_report", "No run reports supplied")
    try:
        output = []
        for conditions, reports in groups.values():
            group = _group(conditions, reports)
            if goals is not None:
                group["requested_goal"] = _requested_goal(conditions, reports, goals)
            output.append(group)
        return {"schema_version": "g1-run-evaluation-v1", "unique_runs": len(seen), "groups": output}
    except AgentError:
        raise
    except (TypeError, KeyError, AttributeError) as exc:
        raise AgentError("invalid_report", "Incomplete run metrics") from exc
