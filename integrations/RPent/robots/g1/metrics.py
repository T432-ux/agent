# Copyright 2026 The contributors to this file.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Separate planner, tool and executor timings without counting nested work twice."""

import json
import math
import statistics
import time
from collections import Counter
from pathlib import Path
from typing import Any

from rpent.evaluation import RunFinalizationContext, write_json_atomic
from rpent.tools.base import ToolResult

PLACEMENT_TOOLS = {"run_pick_place", "place_object"}


def _durations(seconds: list[float]) -> dict[str, Any]:
    values = sorted(value * 1000 for value in seconds)
    return {
        "count": len(values),
        "p50_ms": round(statistics.median(values), 3) if values else None,
        "p95_ms": round(values[math.ceil(0.95 * len(values)) - 1], 3)
        if values
        else None,
        "sum_ms": round(sum(values), 3),
    }


def _busy_ms(spans: list[dict[str, Any]]) -> float:
    end = total = 0.0
    for span in sorted(spans, key=lambda row: row["started_s"]):
        start = span["started_s"]
        stop = start + span["elapsed_s"]
        total += max(0.0, stop - max(start, end))
        end = max(end, stop)
    return round(total * 1000, 3)


def _between_tools(tools: list[dict[str, Any]]) -> list[float]:
    """Gaps include planner, transport and possible operator time, not just inference."""
    gaps = []
    previous_end = None
    for span in sorted(tools, key=lambda row: row["started_s"]):
        start = span["started_s"]
        stop = start + span["elapsed_s"]
        if previous_end is not None and start > previous_end:
            gaps.append(start - previous_end)
        previous_end = max(previous_end, stop) if previous_end is not None else stop
    return gaps


def _cycles(
    requests: list[dict[str, Any]], tools: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Group tools between successive API requests by time, not message IDs."""
    cycles = []
    ordered = sorted(requests, key=lambda row: row["started_s"])
    for index, request in enumerate(ordered):
        start = request["started_s"]
        end = start + request["elapsed_s"]
        next_start = (
            ordered[index + 1]["started_s"] if index + 1 < len(ordered) else math.inf
        )
        batch = [row for row in tools if end <= row["started_s"] < next_start]
        last = max((row["started_s"] + row["elapsed_s"] for row in batch), default=end)
        cycles.append(
            {
                "turn": index + 1,
                "model_ms": round(request["elapsed_s"] * 1000, 3),
                "model_ok": request["ok"],
                "error_type": request.get("error_type"),
                "offered_tools": request.get("offered_tools"),
                "returned_tools": request.get("returned_tools"),
                "tool_images_in_context": request.get("tool_images_in_context"),
                "tool_image_bytes_in_context": request.get(
                    "tool_image_bytes_in_context"
                ),
                "omitted_tool_images": request.get("omitted_tool_images"),
                "input_tokens": request.get("input_tokens"),
                "output_tokens": request.get("output_tokens"),
                "tools": [row["name"] for row in batch],
                "tool_union_ms": _busy_ms(batch),
                "cycle_ms": round((last - start) * 1000, 3),
            }
        )
    return cycles


def _tool_samples(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep raw samples for pooled percentiles across runs and sessions."""
    return [
        {
            "name": row["name"],
            "ms": round(row["elapsed_s"] * 1000, 3),
            "ok": row["ok"],
            "text_bytes": row["text_bytes"],
            "image_bytes": row["image_bytes"],
            **{
                key: row[key]
                for key in (
                    "server_ms",
                    "segmentation_ms",
                    "receipt_age_s",
                    "stale",
                    "base_link_status",
                    "pose_receipt_span_s",
                    "support_plane_status",
                    "plane_median_residual_m",
                )
                if row.get(key) is not None
            },
        }
        for row in tools
    ]


def tool_span(name: str, started: float, result: ToolResult) -> dict[str, Any]:
    """Retain timings, feedback quality and payload sizes, not model or image content."""
    data = result.data
    record = {
        "name": name,
        "started_s": started,
        "elapsed_s": time.perf_counter() - started,
        "ok": not result.is_error,
        "text_bytes": len(result.to_text().encode()),
        "image_bytes": sum(map(len, result.images)),
    }
    if result.is_error:
        error = data["error"]
        code = error.get("code") if isinstance(error, dict) else data.get("code")
        record["error_code"] = code if isinstance(code, str) else "unspecified"
    if name in {
        "look",
        "find_object",
        "measure_rgbd",
        "get_rgbd_view",
        "refine_object",
        "segment_object",
    }:
        record.update(
            frame_id=data.get("frame_id"),
            stale=data.get("stale"),
            receipt_age_s=data.get("receipt_age_s"),
            statuses=[row["status"] for row in data.get("matches", [])],
            region_failures=sum(not row["ok"] for row in data.get("regions", [])),
            server_ms=data.get("tool_ms"),
            segmentation_ms=data.get("segmentation_ms"),
        )
        preview = data.get("base_link_preview")
        if isinstance(preview, dict):
            key = "basis" if preview.get("available") is True else "reason"
            record["base_link_status"] = preview.get(key, "unknown")
            record["pose_receipt_span_s"] = preview.get("receipt_span_s")
        plane = data.get("support_plane")
        if isinstance(plane, dict):
            if plane.get("available") is True:
                record["support_plane_status"] = "available"
                record["plane_median_residual_m"] = plane.get("quality", {}).get(
                    "median_residual_m"
                )
            else:
                record["support_plane_status"] = plane.get("reason", "unknown")
    return record


def episode_timing(episode: dict[str, Any], task_kind: str) -> dict[str, Any]:
    """Derive queue and stage intervals in the executor's own clock domain."""
    events = episode["events"]
    task = episode["task"]
    plan = episode["plan"]
    binding = plan.get("manipulation") or plan.get("request", {})
    stages = []
    running = None
    current = None
    first_command = None
    placement = None
    motion_steps = []
    motion_final = None
    for event in events:
        stamp = event["monotonic_s"]
        if event["kind"] == "running":
            running = stamp
        elif event["kind"] == "command_sent" and first_command is None:
            first_command = stamp
        elif event["kind"] == "placement_checked":
            placement = event["data"]
        elif event["kind"] == "motion_step":
            motion_steps.append(event["data"])
        elif event["kind"] == "motion_checked":
            motion_final = event["data"]
        elif event["kind"] == "stage_started":
            current = (event["data"]["stage"], stamp)
        elif event["kind"] == "stage_completed" and current is not None:
            stages.append(
                {"name": current[0], "ms": round((stamp - current[1]) * 1000, 3)}
            )
            current = None
    start = events[0]["monotonic_s"]
    motion = {}
    if task_kind == "motion":
        motion["motion"] = {
            "moves_mm": binding["moves_mm"],
            "positions_m": [
                motion_steps[0]["start_m"],
                *(s["measured_m"] for s in motion_steps),
            ]
            if motion_steps
            else [],
            "verified_steps": [
                s["index"] == i
                and s["verified"]
                and s["held"]
                and s["unchanged_others"]
                for i, s in enumerate(motion_steps, 1)
            ],
            "final": motion_final,
        }
        if binding.get("alignments"):
            motion["motion"].update(
                alignments=binding["alignments"],
                alignment_checks=[s.get("alignments", []) for s in motion_steps],
            )
    return {
        "execution_id": episode["episode_id"],
        "kind": task_kind,
        "object_id": binding.get("object_id"),
        "target_id": binding.get("target_id"),
        "relation": binding.get("relation", "inside")
        if task_kind == "pick_place"
        else None,
        "placement": placement,
        **motion,
        "scope": episode["validation_scope"],
        "outcome": episode["outcome"],
        "error_code": (task.get("error") or {}).get("code"),
        "command_count": task["command_count"],
        "task_verified": task.get("task_verified") is True,
        "object_task_success": task.get("object_task_success"),
        "queue_ms": round((running - start) * 1000, 3) if running is not None else None,
        "first_command_ms": round((first_command - start) * 1000, 3)
        if first_command is not None
        else None,
        "executor_ms": round((events[-1]["monotonic_s"] - start) * 1000, 3),
        "completed_stages": stages,
        "interrupted_stage": current[0] if current else None,
        "verification_pending": sum(
            event["kind"] == "verification_pending" for event in events
        ),
    }


def _outcomes(trace: dict[str, Any]) -> dict[str, Any]:
    attempts = [
        row for row in trace.get("executions", []) if row["kind"] == "pick_place"
    ]
    goals: dict[tuple[str, str, str], list[bool]] = {}
    for row in attempts:
        pair = (row["object_id"], row["target_id"], row.get("relation", "inside"))
        goals.setdefault(pair, []).append(
            row["outcome"] == "completed"
            and row["task_verified"]
            and row["object_task_success"] is True
        )
    return {
        "calls": sum(row["name"] in PLACEMENT_TOOLS for row in trace.get("tools", [])),
        "executions": len(attempts),
        "unconfirmed": sum(row["outcome"] == "unconfirmed" for row in attempts),
        "goals": [
            {
                "object_id": pair[0],
                "target_id": pair[1],
                "relation": pair[2],
                "executions": len(verified),
                "first_verified": verified[0],
                "last_verified": verified[-1],
                "any_verified": any(verified),
            }
            for pair, verified in goals.items()
        ],
        "failed_executor_ms": round(
            sum(
                row["executor_ms"]
                for row in attempts
                if row["outcome"] != "completed" and row["executor_ms"] is not None
            ),
            3,
        ),
    }


def finalize_run(context: RunFinalizationContext) -> Path:
    """Join the current G1 toolkit trace and planner stats for this CLI run."""
    path = context.output_dir / "g1_trace.json"
    trace = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    run_id = context.task_desc["run_id"]
    if trace.get("run_id") != run_id:
        trace = {}
    tools = sorted(trace.get("tools", []), key=lambda row: row["started_s"])
    requests = context.stats.get("model_requests")
    if requests:
        requests = sorted(requests, key=lambda row: row["started_s"])
    spans = (requests or []) + tools
    wall_ms = round(context.elapsed_s * 1000, 3)
    busy = _busy_ms(spans)
    window_ms = 0.0
    if spans:
        window_ms = 1000 * (
            max(row["started_s"] + row["elapsed_s"] for row in spans)
            - min(row["started_s"] for row in spans)
        )
    by_tool = {}
    for name in sorted({row["name"] for row in tools}):
        calls = [row for row in tools if row["name"] == name]
        by_tool[name] = {
            **_durations([row["elapsed_s"] for row in calls]),
            "failed": sum(not row["ok"] for row in calls),
            "text_bytes": sum(row["text_bytes"] for row in calls),
            "image_bytes": sum(row["image_bytes"] for row in calls),
        }
    finish = context.finish_result or {}
    first_request = requests[0]["started_s"] if requests else None
    opened = trace.get("opened_s")
    first_pick = next(
        (row["started_s"] for row in tools if row["name"] in PLACEMENT_TOOLS), None
    )
    first_action = next(
        (
            row["started_s"]
            for row in tools
            if row["name"] in PLACEMENT_TOOLS or row["name"] == "act"
        ),
        None,
    )
    report = {
        "schema_version": "g1-metrics-v1",
        "run_id": run_id,
        "scenario_key": context.task_desc.get("scenario_key"),
        "evaluation_label": context.task_desc.get("evaluation_label"),
        "tool_image_budget": context.task_desc.get("tool_image_budget"),
        "max_tokens": context.task_desc.get("max_tokens"),
        "no_images": context.task_desc.get("no_images"),
        "cameras": context.task_desc.get("cameras"),
        "interactive": context.task_desc.get("interactive", False),
        "validation_scope": trace.get("scope"),
        "max_turns": context.max_turns,
        "timeout_s": context.planner_timeout_s,
        "backend": context.task_desc["backend"],
        "mock_vision": context.task_desc.get("mock_vision"),
        "mock_initial_view": context.task_desc.get("mock_initial_view", False),
        "mock_refresh": context.task_desc.get("mock_refresh", False),
        "mock_transfers": context.task_desc.get("mock_transfers", 1),
        "declared_relations": trace.get("declared_relations"),
        "concluded_transfers": trace.get("concluded_transfers"),
        "mock_source_order": context.task_desc.get("mock_source_order"),
        "mock_target_order": context.task_desc.get("mock_target_order"),
        "mock_fault": context.task_desc.get("mock_fault"),
        "rgbd": context.task_desc["rgbd"],
        "sam3": context.task_desc.get("sam3", False),
        "planner": context.planner,
        "model": context.model,
        "reasoning_effort": context.reasoning_effort,
        "planner_error": context.agent_error is not None,
        "request_budget_exhausted": context.stats.get("request_budget_exhausted"),
        "planner_timeout": context.stats.get("planner_timeout"),
        "finish_status": finish.get("status"),
        "assessment": finish.get("assessment"),
        "object_task_success_verified": context.environment_success,
        "wall_ms": wall_ms,
        "instrumented_union_ms": busy,
        "unattributed_ms": round(wall_ms - busy, 3) if wall_ms >= busy else None,
        "outside_span_window_ms": round(wall_ms - window_ms, 3)
        if spans and wall_ms >= window_ms
        else None,
        "between_tools": _durations(_between_tools(tools)),
        "api_cycles": _cycles(requests, tools) if requests is not None else None,
        "toolkit_to_first_request_ms": round(1000 * (first_request - opened), 3)
        if first_request is not None and opened is not None and first_request >= opened
        else None,
        "first_request_to_pick_call_ms": round(1000 * (first_pick - first_request), 3)
        if first_request is not None
        and first_pick is not None
        and first_pick >= first_request
        else None,
        "first_request_to_action_ms": round(1000 * (first_action - first_request), 3)
        if first_request is not None
        and first_action is not None
        and first_action >= first_request
        else None,
        "toolkit_to_first_pick_call_ms": round(1000 * (first_pick - opened), 3)
        if first_pick is not None and opened is not None and first_pick >= opened
        else None,
        "usage": {
            key: context.stats.get(key)
            for key in (
                "turns_used",
                "tool_calls",
                "total_input_tokens",
                "total_output_tokens",
                "total_cached_input_tokens",
                "total_reasoning_output_tokens",
                "total_cache_creation_input_tokens",
                "total_cache_read_input_tokens",
            )
        },
        "model_requests": None
        if requests is None
        else {
            **_durations([row["elapsed_s"] for row in requests]),
            "failed": sum(not row["ok"] for row in requests),
        },
        "tool_call_responses": None
        if requests is None
        else _durations(
            [
                row["elapsed_s"]
                for row in requests
                if row["ok"] and row.get("returned_tools")
            ]
        ),
        "tool_trace_available": bool(trace),
        "tools": by_tool,
        "tool_samples": _tool_samples(tools) if trace else None,
        "tool_union_ms": _busy_ms(tools) if trace else None,
        "tool_text_bytes": sum(row["text_bytes"] for row in tools) if trace else None,
        "tool_image_bytes": sum(row["image_bytes"] for row in tools) if trace else None,
        "tool_error_codes": dict(
            Counter(row["error_code"] for row in tools if row.get("error_code"))
        ),
        "planning_rpc": _durations(trace.get("planning_s", [])),
        **(
            {
                "visual_captures": {
                    **_durations(
                        [row["elapsed_s"] for row in trace["visual_captures"]]
                    ),
                    "retries": sum(row["retry"] for row in trace["visual_captures"]),
                    "stale": sum(row["stale"] for row in trace["visual_captures"]),
                    "failed": sum(row["failed"] for row in trace["visual_captures"]),
                    "receipt_age": _durations(
                        [
                            row["receipt_age_s"]
                            for row in trace["visual_captures"]
                            if row["receipt_age_s"] is not None
                        ]
                    ),
                }
            }
            if "visual_captures" in trace
            else {}
        ),
        "attached_view": {
            **_durations([row["elapsed_s"] for row in trace.get("refreshes", [])]),
            "failed": sum(not row["ok"] for row in trace.get("refreshes", [])),
        },
        "pick_place": _outcomes(trace),
        "observation_age": _durations(
            [
                row["receipt_age_s"]
                for row in tools
                if row.get("receipt_age_s") is not None
            ]
        ),
        "stale_queries": sum(row.get("stale") is True for row in tools),
        "search_statuses": dict(
            Counter(status for row in tools for status in row.get("statuses", []))
        ),
        "region_failures": sum(row.get("region_failures", 0) for row in tools),
        "executions": trace.get("executions", []),
    }
    if report["mock_transfers"] == "compose":
        motions = [row for row in report["executions"] if row["kind"] == "motion"]
        report["motion"] = {
            "calls": sum(row["name"] == "act" for row in tools),
            "executions": len(motions),
            "verified": sum(
                row["outcome"] == "completed"
                and row["task_verified"] is True
                and row["object_task_success"] is True
                for row in motions
            ),
        }
    archive = context.output_dir / "metrics"
    archive.mkdir(parents=True, exist_ok=True)
    write_json_atomic(archive / f"g1_metrics_{run_id}.json", report)
    return write_json_atomic(context.output_dir / "g1_metrics.json", report)
