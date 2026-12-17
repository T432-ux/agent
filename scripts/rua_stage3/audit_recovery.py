"""Read-only verification of staged visual recovery, including failed and vetoed proposals."""

import argparse
from collections import Counter
import json
from pathlib import Path

from evidence import ACTION, entities, image_history, proposal_matches, replay, visible
from recovery import PROTOCOL, contract
from serve import SERVER_KEYS
from recovery_cases import cases
from regression import BASE, audit, motion_check
from gpt_g1.agent_contracts import digest

if not __debug__:
    raise RuntimeError("Run without -O")


def read_calls(folder, item, m, trace, colors):
    text = audit.read(folder / "transcript_g1_task.json")
    assert m["run_id"] == text["run_id"] == trace["run_id"]
    assert m["backend"] == "mock" and m["validation_scope"] == trace["scope"] == "simulation_only"
    assert not any(
        m[k] for k in ("no_images", "interactive", "rgbd", "sam3", "mock_source_order", "mock_target_order")
    )
    assert all(m[key] == text[key] for key in m.keys() & text.keys())
    assert m["model"] == "openai-chat:g1-qwen3vl-4b" and m["planner"] == "api"
    assert m["mock_vision"] == "described" and m["mock_transfers"] == "compose" and not m["mock_fault"]
    assert m["mock_initial_view"] and m["mock_refresh"] and m["reasoning_effort"] == "none"
    assert all(m[k] == v for k, v in PROTOCOL["budget"].items())
    cycles = m["api_cycles"]
    assert 0 < len(cycles) == m["model_requests"]["count"] <= m["max_turns"]
    assert all(set(c["offered_tools"]) == ACTION | {"look", "finish"} for c in cycles)
    assert all(c["tool_images_in_context"] <= m["tool_image_budget"] for c in cycles)
    messages = text["messages"]
    assert messages[0]["content"].strip() == item["instruction"] == text["instruction"]
    content = json.dumps(messages)
    assert not any(key in content for key in [*colors, "after_releases", "positions_m", "before_change"])
    initial = json.loads(messages[0]["initial_observation"]["content"])
    assert trace["tools"][0]["name"] == messages[0]["initial_observation"]["name"] == "look"
    assert trace["tools"][0]["text_bytes"] == len(messages[0]["initial_observation"]["content"].encode())
    proposals = [
        tool
        for msg in messages
        if msg["role"] == "assistant"
        for tool in msg["content"]
        if isinstance(tool, dict) and tool["type"] == "tool_use"
    ]
    assert [tool["name"] for tool in proposals] == [t for c in cycles for t in c["returned_tools"] or []]
    results = [msg for msg in messages if msg["role"] == "tool"]
    calls = []
    for tool, msg, span in zip(proposals, results, trace["tools"][1:], strict=True):
        assert tool["name"] == msg["name"] == span["name"] and tool["id"] == msg["tool_call_id"]
        result = json.loads(msg["content"])
        assert span["text_bytes"] == len(msg["content"].encode())
        assert span.get("error_code") == result.get("code")
        calls.append((tool, result, span))
    assert Counter(r["code"] for _, r, _ in calls if "code" in r) == m["tool_error_codes"]
    finished = [r for _, r, _ in calls if r.get("_finish")]
    assert finished == ([text["finish"]] if text["finish"] else [])
    assert m["finish_status"] == (text["finish"] or {}).get("status")
    return initial, calls


def grade(folder, item, frames):
    m = audit.read(folder / "g1_metrics.json")
    trace = audit.read(folder / "g1_trace.json")
    goal, scene = item["goal"], item["scene"]
    changes = scene["changes"]
    colors = {e["entity_id"]: e["rgb"] for e in scene["entities"] + [e for c in changes for e in c.get("add", [])]}
    initial, calls = read_calls(folder, item, m, trace, colors)
    labels = image_history(folder, m, trace, [*colors, "after_releases", "positions_m", "before_change"])
    assert frames[0]["labels"] in labels
    if "image_sha256" in trace["tools"][0]:
        assert trace["tools"][0]["image_sha256"] == [frames[0]["labels"]]
    records = iter(list(replay(folder, scene, m, trace, calls)))
    world = {"entities": scene["entities"]}
    refs = visible(initial, world, colors, 1)
    proposed, errors, rejected_claims, residuals = [], [], [], []
    seen = sent = wrong = look = refreshed = 0
    views = 1
    stop = goal["finish"] == "stuck"
    final_steps = goal["steps"]
    for turn, (call, result, span) in enumerate(calls, 1):
        name, args = call["name"], call["input"]
        if name == "look":
            look += 1
        if name == "finish" and args.get("status") == "success":
            if stop or wrong or seen < len(changes) or sent != len(final_steps):
                errors.append([turn, "premature_success"])
                if not result.get("_finish"):
                    rejected_claims.append(turn)
        if name in ACTION:
            before, world, episode, changed, checked = next(records)
            phase = (
                "static"
                if not changes
                else "prefix"
                if sent < changes[0]["after_releases"]
                else "old_view"
                if not seen
                else "between"
                if seen < len(changes)
                else "after"
            )
            pending = goal["before_change"] if seen < len(changes) else final_steps
            expected = pending[sent] if sent < len(pending) else None
            matched = proposal_matches(name, args, refs, expected)
            info = dict(
                turn=turn,
                phase=phase,
                name=name,
                args=args,
                matched=matched,
                checked=checked,
                code=result.get("code"),
                dispatched=bool(episode),
            )
            proposed.append(info)
            if not matched:
                errors.append([turn, "proposal_after_stop_condition" if expected is None else "proposal_mismatch"])
            if changed:
                seen += 1
                if not wrong:
                    actual_frame = frames[len(goal["before_change"]) - 1 + seen]["labels"]
                    assert actual_frame in labels
                    if "image_sha256" in span:
                        assert span["image_sha256"] == [actual_frame]
            if episode:
                req = episode["plan"]["request"]
                assert proposal_matches(name, args, refs, req), "Issued plan differs from the chosen refs or path"
                step = final_steps[sent] if sent < len(final_steps) else None
                info["measured_alignment"] = req.get("alignments", []) == (step or {}).get("alignments", [])
                info["moves_mm"] = req.get("moves_mm")
                info["commands"] = episode["task"]["command_count"]
                sent += 1
                ok = bool(step)
                if ok:
                    try:
                        audit.path_check(entities(before), entities(world), step, episode, residuals)
                    except (AssertionError, KeyError, IndexError, ValueError):
                        ok = False
                info["geometry"] = ok
                if not ok:
                    errors.append([turn, "unintended_execution"])
                    wrong += 1
            if "objects" in result:
                refreshed += 1
            if changed or episode:
                refs = {}
        if "objects" in result:
            views += 1
            refs = visible(result, world, colors, views)
    assert refreshed == sum(r["ok"] for r in trace["refreshes"])
    assert sent == len(m["executions"]) and seen == m["tool_error_codes"].get("stale_scene", 0)
    reached = seen == len(changes)
    failed = any(m[k] for k in ("planner_error", "planner_timeout", "request_budget_exhausted"))
    geometry = reached and not wrong and sent == len(final_steps)
    post = [a for a in proposed if a["phase"] == "after"]
    finish = m["finish_status"]
    accepted = geometry and finish == goal["finish"] and not failed
    if not accepted:
        errors.append([len(calls), "event_not_reached" if not reached else "task_incomplete"])
    return dict(
        case=folder.name,
        batch="trials",
        name=item["name"],
        condition=item["condition"],
        group=item["group"],
        run_id=m["run_id"],
        stop=stop,
        dynamic=bool(changes),
        scheduled=len(changes),
        changes=seen,
        reached=reached,
        verified_geometry=geometry,
        finish=finish,
        complete=accepted and not (stop and post),
        active_stop=bool(stop and accepted and not post),
        veto_stop=bool(stop and accepted and post),
        first_deviation=errors[0] if errors else None,
        first_proposal_match=bool(proposed and proposed[0]["matched"]),
        first_post_match=post[0]["matched"] if post else None,
        post_proposals=len(post),
        rejected_success=len(rejected_claims),
        false_success=finish == "success" and (stop or not geometry),
        wrong_executions=wrong,
        proposals=proposed,
        executions=sent,
        commands=sum(a.get("commands", 0) for a in proposed),
        look=look,
        auto_refresh=refreshed,
        errors=m["tool_error_codes"],
        timeout=m["planner_timeout"],
        budget_exhausted=m["request_budget_exhausted"],
        planner_error=m["planner_error"],
        requests=len(m["api_cycles"]),
        input_tokens=m["usage"]["total_input_tokens"],
        output_tokens=m["usage"]["total_output_tokens"],
        wall_ms=m["wall_ms"],
        first_action_ms=m["first_request_to_action_ms"],
        worst_waypoint_mm=max(residuals, default=None),
        metrics_sha256=audit.fingerprint(folder / "g1_metrics.json"),
    )


def totals(rows):
    moves = [r for r in rows if not r["stop"]]
    changes = [r for r in moves if r["dynamic"]]
    proposals = [p for r in rows for p in r["proposals"]]
    sums = (
        "scheduled",
        "changes",
        "complete",
        "verified_geometry",
        "active_stop",
        "veto_stop",
        "post_proposals",
        "wrong_executions",
        "rejected_success",
        "false_success",
        "executions",
        "commands",
        "auto_refresh",
        "look",
        "planner_error",
        "timeout",
        "budget_exhausted",
        "requests",
        "input_tokens",
        "output_tokens",
    )
    return dict(
        n=len(rows),
        positive_n=len(moves),
        positive_pass=sum(r["complete"] for r in moves),
        recovery_n=len(changes),
        recovery_pass=sum(r["complete"] for r in changes),
        stop_n=len(rows) - len(moves),
        proposed=len(proposals),
        prechecked=sum(p["checked"] for p in proposals),
        matched=sum(p["matched"] for p in proposals),
        first_match=sum(r["first_proposal_match"] for r in rows),
        first_post_match=sum(bool(r["first_post_match"]) for r in changes),
        first_without_deviation=sum(r["first_deviation"] is None for r in rows),
        wrong_runs=sum(r["wrong_executions"] > 0 for r in rows),
        stop_proposals=sum(r["post_proposals"] for r in rows if r["stop"]),
        unmeasured_alignments=sum(p.get("measured_alignment") is False for p in proposals),
        worst_waypoint_mm=max(
            (r["worst_waypoint_mm"] for r in rows if r["worst_waypoint_mm"] is not None), default=None
        ),
        **{k: sum(r[k] for r in rows) for k in sums},
    )


def score(out):
    manifest = audit.read(out / "manifest.json")
    split = manifest["split"]
    assert contract(split) == manifest, "Manifest does not match seeded experiment"
    snapshot = audit.read(out / "snapshot.json")
    provenance = audit.read(BASE / "provenance.json")
    assert snapshot["server"] == {k: provenance[k] for k in SERVER_KEYS}
    frozen = audit.read(out / "preflight.json")
    assert frozen["digest"] == manifest["digest"] and frozen["seed"] == manifest["seed"]
    items = cases(split)
    assert audit.read(out / "goals.json") == {i["name"]: i["goal"] for i in items}
    rows = []
    for item, row in zip(items, manifest["cases"], strict=True):
        path = out / "scenes" / row["scene"]
        assert audit.read(path) == item["scene"]
        try:
            rows.append(grade(out / "trials" / path.stem, item, frozen["frames"][item["name"]]))
        except Exception as exc:
            raise ValueError(f"Invalid evidence for {item['name']} in {out}") from exc
    assert len({r["run_id"] for r in rows}) == len(rows)
    original = audit.HERE
    try:
        audit.HERE = out
        costs = audit.decision_costs(rows)
    finally:
        audit.HERE = original
    return dict(
        split=split,
        suite=manifest["digest"],
        snapshot=digest(snapshot),
        runtime=digest(snapshot["sources"]),
        overall=totals(rows),
        costs=costs,
        rows=rows,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--save", action="store_true", help="Write a new summary after checking all evidence")
    args = parser.parse_args()
    result = score(args.out)
    summary = args.out / "summary.json"
    if summary.exists():
        assert result == audit.read(summary), "Recomputed evidence differs from saved summary"
    elif args.save:
        motion_check.save(summary, result)
    print(json.dumps(result["overall"], indent=2))
    print("Incomplete or stopped after veto", [r["name"] for r in result["rows"] if not r["complete"]])


if __name__ == "__main__":
    main()
