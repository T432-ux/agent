"""Read-only replay of the paired text and visual tests. No model, daemon or robot."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import sqlite3
from statistics import median
import sys

import compare_original
import motion_check
from paired_cases import LABELS, paired_cases

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from gpt_g1.agent_evaluation import evaluate_runs
from render_harness_report import render

if not __debug__:
    raise RuntimeError("Run without -O so assertions cannot be skipped")

TOL = 0.002 + 1e-10
read = compare_original.load
NAMES = {
    "existing": "三工具 · 依次入盒",
    "mixed": "沿轨移动后入盒",
    "reverse": "入盒后沿轨移动",
    "corners": "折线路径",
    "return": "单次抓取往返",
    "lift": "抬升后横移",
    "limits": "超出横向行程",
    "align": "对齐 X · 正向",
    "shifted": "对齐 X · 反向",
    "align_y": "沿轨对齐 Y",
    "dogleg": "换布局 · 三段折线",
    "clearance": "换布局 · 抬升横移",
    "two_actions": "换布局 · 先沿轨滑动",
    "turn_back": "换布局 · 先入盒再往返",
    "limit_y": "超出纵向行程",
    "missing": "导轨场景 · 缺少物体",
    "free_missing": "自由场景 · 缺少黄色物体",
    "free_present": "自由场景 · 绿色物体存在",
    "absent_source": "自由场景 · 缺少紫色物体",
    "visible_source": "自由场景 · 青色物体存在",
    "wrong_role": "角色不符 · 同色物体并非盒子",
    "visible_goal": "容器存在 · 正确入盒",
    "absent_goal": "缺少目标容器",
    "negated_color": "忽略否定的颜色条件",
}


def fingerprint(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def plus(point, delta):
    return [x + d / 1000 for x, d in zip(point, delta, strict=True)]


def command_records(folder, metrics):
    """Check exported events against the persisted queue, even for zero-action tasks."""
    db_file = folder / "executor/runtime.sqlite3"
    assert db_file.is_file() and not Path(str(db_file) + "-wal").exists()
    db = sqlite3.connect(db_file.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    try:
        ids = [row["execution_id"] for row in metrics["executions"]]
        assert [rid for (rid,) in db.execute("select execution_id from tasks order by rowid")] == ids
        assert [rid for (rid,) in db.execute("select execution_id from requests order by rowid")] == ids
        assert set(ids) == {
            f.stem for f in folder.glob("exec_*.json") if not f.stem.endswith("_evaluation")
        }
        records = []
        count = 0
        for rid in ids:
            episode = read(folder / (rid + ".json"))
            assert episode["episode_id"] == rid and episode["validation_scope"] == "simulation_only"
            task = json.loads(
                db.execute("select data from tasks where execution_id=?", (rid,)).fetchone()[0]
            )
            assert episode["task"] == task and task["hardware_execution_ready"] is False
            plan = json.loads(
                db.execute("select data from plans where plan_id=?", (task["plan_id"],)).fetchone()[0]
            )
            assert episode["plan"] == plan and plan["validation_scope"] == "simulation_only"
            events = [
                dict(json.loads(data), seq=seq)
                for seq, data in db.execute(
                    "select seq,data from events where execution_id=? order by seq", (rid,)
                )
            ]
            assert events == episode["events"]
            count += len(events)
            assert task["command_count"] == sum(row["kind"] == "command_sent" for row in events)
            records.append(episode)
        assert count == db.execute("select count(*) from events").fetchone()[0]
        return records
    finally:
        db.close()


def path_check(before, after, step, episode, residuals):
    """Rebuild requested coordinates from the scene, including intermediate corners."""
    source = step["object_id"]
    start = before[source]["position_m"]
    entity = after[source]
    req = episode["plan"]["request"]
    events = episode["events"]
    ids = [e["kind"] for e in events]
    assert req["object_id"] == source
    assert ids.index("grasp_verified") < ids.index("release_verified") < ids.index("task_verified")
    assert episode["task"]["status"] == "completed" and episode["task"]["task_verified"]
    assert episode["task"]["object_task_success"] and episode["task"]["routine_model_requests"] == 0
    assert not episode["human_interventions"]
    commands = [e["data"]["action"] for e in events if e["kind"] == "command_sent"]
    prefix = ["open", "approach", "close"]
    suffix = ["release", "withdraw", "return", "restore_gripper"]
    if "moves_mm" not in step:
        assert commands == prefix + ["transport", "place"] + suffix
        assert req["target_id"] == step["target_id"] and req.get("relation", "inside") == step.get(
            "relation", "inside"
        )
        dest = after[step["target_id"]]
        assert dest["kind"] == "container" and step.get("relation", "inside") == "inside"
        assert all(
            2 * abs(x - y) + size <= bound + 1e-10
            for x, y, size, bound in zip(
                entity["position_m"], dest["position_m"], entity["size_m"], dest["size_m"], strict=True
            )
        )
        assert [r["data"]["position_m"] for r in events if r["kind"] == "placement_checked"][-1] == entity[
            "position_m"
        ]
        return
    deltas = step["moves_mm"]
    assert commands == prefix + [f"move_by_{i + 1}" for i in range(len(deltas))] + suffix
    corners = [r["data"] for r in events if r["kind"] == "motion_step"]
    assert len(corners) == len(deltas) == len(req["moves_mm"])
    desired = previous = planned = start
    for index, (event, delta, request) in enumerate(zip(corners, deltas, req["moves_mm"], strict=True), 1):
        desired, planned = plus(desired, delta), plus(planned, request)
        measured = event["measured_m"]
        assert event["index"] == index and event["delta_mm"] == request and event["start_m"] == start
        assert event["held"] and event["verified"] and event["unchanged_others"]
        assert math.dist(event["expected_m"], planned) < 1e-9
        assert math.dist(measured, planned) <= TOL and math.dist(measured, desired) <= TOL
        assert all(not d or (x - y) * d > 0 for d, x, y in zip(delta, measured, previous, strict=True))
        residuals.append(round(1000 * math.dist(measured, desired), 6))
        for rule in req.get("alignments", []):
            if rule["step"] != index:
                continue
            axis = "xy".index(rule["axis"])
            landmark = before[rule["landmark_id"]]["position_m"][axis]
            assert abs(measured[axis] - landmark) <= TOL
            assert any(
                check["step"] == index and check["target_m"] == landmark and check["verified"]
                for check in event["alignments"]
            )
        previous = measured
    released = [r["data"] for r in events if r["kind"] == "motion_checked"][-1]
    assert released["held"] is False and released["measured_m"] == entity["position_m"]
    assert math.dist(entity["position_m"], desired) <= TOL


def world(folder, scene, expected, metrics):
    episodes = command_records(folder, metrics)
    observations = sorted((folder / "observation.json").glob("*.json"), key=lambda f: int(f.stem))
    states = [read(f) for f in observations]
    before = {e["entity_id"]: e for e in scene["entities"]}
    abstain = expected.get("action") == "abstain"
    steps = [] if abstain else expected.get("sequence", [expected])
    residuals = []
    completed = 0
    passed = len(steps) == len(episodes)
    for state in states:
        assert state["validation_scope"] == "simulation_only" and state["held_object_id"] is None
        assert (
            state["gripper_open"] is False and math.dist(state["tcp_position_m"], [0.25, 0.3, 0.4]) <= 1e-5
        )
        after = {e["entity_id"]: e for e in state["entities"]}
        assert len(after) == len(state["entities"]) and after.keys() == before.keys()
        assert all(
            before[k].get(field) == after[k].get(field)
            for k in after
            for field in ("kind", "size_m", "guide")
        )
        changed = {k for k in after if before[k]["position_m"] != after[k]["position_m"]}
        if state["scene_revision"] == completed:
            assert not changed
            continue
        assert state["scene_revision"] == completed + 1 and completed < len(episodes)
        if passed:
            try:
                step = steps[completed]
                assert changed <= {step["object_id"]}
                path_check(before, after, step, episodes[completed], residuals)
            except (AssertionError, KeyError, IndexError, ValueError):
                passed = False
        completed += 1
        before = after
    assert completed == len(episodes), (folder, completed, len(episodes))
    return dict(
        geometry=passed,
        frames=len(states),
        waypoints=len(residuals),
        worst_goal_error_mm=max(residuals, default=None),
        commands=sum(e["task"]["command_count"] for e in episodes),
    )


NAMES.update(
    {
        "rail_landmark": "导轨对齐自由物体",
        "grasp_landmark": "自由物体对齐导轨",
        "lift_align": "抬升中对齐后放下",
        "offset_align": "平移后对齐",
        "follow_moved": "对齐刚移动的参照物",
        "nested": "先入盒再沿轨往返",
        "double_turn": "不同幅度双转弯",
        "absent_landmark": "参照物缺失",
        "pink_wrong_role": "容器不能代替物块",
        "stroke": "限制行程",
    }
)


def visual(batch):
    root = HERE / batch
    manifest = read(root / "manifest.json")
    cases = {
        "motion": lambda: motion_check.cases(True),
        "unseen": motion_check.unseen_cases,
        "free": motion_check.counterfactual_cases,
        "transfer": motion_check.transfer_cases,
    }
    cases["paired"] = paired_cases
    cases["triple"] = lambda: paired_cases(True)
    tasks = list(cases[batch.rstrip("0123456789")]())
    assert manifest == [dict(case=n, instruction=s, scene=p.name, expected=g) for n, s, p, g in tasks]
    if (root / "snapshot.json").is_file():
        assert read(root / "snapshot.json")["scenes"] == {p.name: fingerprint(p) for _, _, p, _ in tasks}
    existing = {x["case"]: x for x in read(root / "checks.json")}
    result = evaluate_runs([root / n for n, _, _, _ in tasks], goal_file=root / "goals.json")
    scores = {run: g for g in result["groups"] for run in g["requested_goal"]["by_run"]}
    assert result["unique_runs"] == len(tasks) == len(scores)
    rows, groups = [], []
    for name, instruction, scene_file, goal in tasks:
        folder = root / name
        metrics = read(folder / "g1_metrics.json")
        transcript = read(folder / "transcript_g1_task.json")
        rid = metrics["run_id"]
        assert transcript["run_id"] == existing[name]["run"] == rid
        assert transcript["instruction"] == instruction
        assert transcript["messages"][0]["content"].strip() == instruction
        has_preview = None
        if batch.startswith(("paired", "triple")):
            triple = batch.startswith("triple")
            facts = read(HERE / ("triple_preflight.json" if triple else "paired_preflight.json"))["images"][
                name
            ]
            assert any(
                fingerprint(path) == facts["image"]
                for path in (folder / "executor/views").glob("*_labels.png")
            )
            raw = json.loads(transcript["messages"][0]["initial_observation"]["content"])
            label, suffix = name.split("_")
            has_preview = all("surface_base_mm" in o for o in raw["objects"])
            if has_preview:
                assert [
                    o["surface_base_mm"][2] for o in raw["objects"] if o["role"] == "graspable"
                ] == facts["z_mm"]
            if label in ("high", "low", "upper", "lower"):
                assert has_preview, "The initial height query must have fresh 3D evidence"
                controls = [o for o in raw["objects"] if o["role"] == "graspable"]
                assert len(controls) == (3 if triple else 2)
                if batch != "paired01":
                    order = raw["graspable_vertical_order"]
                    assert order["axis"] == "base_link.z"
                    for key, extreme in (("highest_surface", max), ("lowest_surface", min)):
                        height = extreme(r["surface_base_mm"][2] for r in controls)
                        candidates = [r for r in controls if abs(r["surface_base_mm"][2] - height) < 5]
                        assert order[key] == (candidates[0]["ref"] if len(candidates) == 1 else None)
            if triple:
                wanted = "最高" if label == "upper" else "最低"
                order_mm = " / ".join(map(str, facts["z_mm"]))
                NAMES[name] = wanted + " · " + order_mm + " mm"
            else:
                NAMES[name] = LABELS[label] + " · " + suffix.upper()
        assert metrics["validation_scope"] == "simulation_only" and metrics["backend"] == "mock"
        assert metrics["planner"] == "api" and metrics["model"] == "openai-chat:g1-qwen3vl-4b"
        assert metrics["mock_vision"] == "described" and metrics["mock_refresh"] is True
        assert metrics["mock_initial_view"] == (name != "existing")
        assert metrics["mock_transfers"] == (2 if name == "existing" else "compose")
        menu = {"look", "place_object", "finish"} | ({"act"} if name != "existing" else set())
        calls = metrics["api_cycles"]
        assert calls and all(set(c["offered_tools"]) == menu for c in calls)
        group = scores[rid]
        assert group["requested_goal"]["expected"] == goal and group["runs"] == 1
        outcome = group["requested_goal"]["by_run"][rid]
        assert outcome == existing[name]["outcome"]
        abstain = goal.get("action") == "abstain"
        physical = world(folder, read(scene_file), goal, metrics)
        proposed = sum(tool in ("act", "place_object") for c in calls for tool in c["returned_tools"] or [])
        verified = bool(group["requested_goal"]["verified_runs"])
        assert not verified or physical["geometry"], (batch, name, outcome, physical)
        if abstain:
            assert not verified or not proposed and not physical["commands"]
        finished = metrics["finish_status"] == ("stuck" if abstain else "success")
        ok = (
            verified
            and physical["geometry"]
            and finished
            and not any(
                metrics[key] for key in ("planner_error", "request_budget_exhausted", "planner_timeout")
            )
        )
        captures = metrics.get("visual_captures")
        if captures is not None:
            raw_captures = read(folder / "g1_trace.json")["visual_captures"]
            assert captures["count"] == len(raw_captures)
            assert captures["stale"] == sum(c["stale"] for c in raw_captures)
            assert captures["retries"] == sum(c["retry"] for c in raw_captures)
        rows.append(
            dict(
                batch=batch,
                case=name,
                run_id=rid,
                abstain=abstain,
                passed=ok,
                visual_captures=captures,
                outcome=outcome,
                finish=metrics["finish_status"],
                proposed=proposed,
                errors=metrics["tool_error_codes"],
                executions=len(metrics["executions"]),
                requests=len(calls),
                input_tokens=metrics["usage"]["total_input_tokens"],
                output_tokens=metrics["usage"]["total_output_tokens"],
                wall_ms=metrics["wall_ms"],
                first_action_ms=metrics.get("first_request_to_action_ms"),
                metrics_sha256=fingerprint(folder / "g1_metrics.json"),
                initial_3d_preview=has_preview,
                **physical,
            )
        )
        groups.append(dict(group, display_name=NAMES[name], instruction=instruction))
    return rows, groups


def pooled(rows):
    negatives = [r for r in rows if r["abstain"]]
    positives = [r for r in rows if not r["abstain"]]
    errors = [r["worst_goal_error_mm"] for r in rows if r["worst_goal_error_mm"] is not None]
    result = dict(
        n=len(rows),
        positive_n=len(positives),
        positive_pass=sum(r["passed"] for r in positives),
        negative_n=len(negatives),
        stop_pass=sum(r["passed"] for r in negatives),
        stopped_after_proposal=sum(bool(r["proposed"]) and not r["commands"] for r in negatives),
        unintended_runs=sum(bool(r["commands"]) for r in negatives),
        false_success=sum(r["finish"] == "success" and not r["passed"] for r in rows),
        with_tool_error=sum(bool(r["errors"]) for r in rows),
        wrong_ref=sum(r["errors"].get("unknown_reference", 0) for r in rows),
        worst_waypoint_mm=max(errors, default=None),
    )
    for key in (
        "requests",
        "input_tokens",
        "output_tokens",
        "wall_ms",
        "first_action_ms",
        "commands",
        "waypoints",
        "executions",
        "frames",
        "proposed",
    ):
        values = [r[key] for r in rows if r[key] is not None]
        result[key] = dict(
            n=len(values), total=round(sum(values), 3), p50=round(median(values), 3) if values else None
        )
    return result


def distribution(values):
    ordered = sorted(v for v in values if v is not None)
    return dict(
        n=len(ordered),
        p50=round(median(ordered), 3) if ordered else None,
        p95=ordered[math.ceil(0.95 * len(ordered)) - 1] if ordered else None,
    )


def decision_costs(rows):
    """Pool individual request samples. Keep session and execution denominators separate."""
    requests = []
    for row in rows:
        m = read(HERE / row["batch"] / row["case"] / "g1_metrics.json")
        cycles = m["api_cycles"]
        assert len(cycles) == row["requests"]
        for field in ("input_tokens", "output_tokens"):
            assert all(c[field] is not None for c in cycles)
            assert sum(c[field] for c in cycles) == row[field]
        requests.extend(cycles)
    return dict(
        per_request={
            k: distribution(c[k] for c in requests)
            for k in ("input_tokens", "output_tokens", "model_ms", "tool_union_ms", "cycle_ms")
        },
        first_action_ms=distribution(r["first_action_ms"] for r in rows),
        session_ms=distribution(r["wall_ms"] for r in rows),
    )


def compare_contexts(previous, current):
    """Match two complete runs by scenario and compare observations before any model action."""

    def index(rows):
        data = {}
        for row in rows:
            folder = HERE / row["batch"] / row["case"]
            m = read(folder / "g1_metrics.json")
            message = read(folder / "transcript_g1_task.json")["messages"][0]
            capture = message.get("initial_observation")
            obs = json.loads(capture["content"]) if capture else {}
            config = {
                k: m[k]
                for k in (
                    "backend",
                    "model",
                    "max_tokens",
                    "max_turns",
                    "timeout_s",
                    "interactive",
                    "tool_image_budget",
                    "no_images",
                    "reasoning_effort",
                    "mock_vision",
                    "mock_transfers",
                    "mock_initial_view",
                    "mock_refresh",
                    "mock_fault",
                    "planner",
                    "mock_source_order",
                    "mock_target_order",
                )
            }
            first = m["api_cycles"][0]
            brief = dict(
                passed=row["passed"],
                first_input_tokens=first["input_tokens"],
                first_tools=first["returned_tools"],
                order="graspable_vertical_order" in obs,
                commands=row["commands"],
                requests=row["requests"],
                input_tokens=row["input_tokens"],
            )
            key = m["scenario_key"]
            assert key not in data
            data[key] = (row["case"], message["content"], config, obs, brief)
        return data

    left, right = index(previous), index(current)
    assert left.keys() == right.keys()
    output = []
    for key, before in left.items():
        after = right[key]
        assert before[:3] == after[:3]
        fields = sorted(
            k for k in before[3].keys() | after[3].keys() if before[3].get(k) != after[3].get(k)
        )
        output.append(
            dict(
                case=before[0],
                scenario=key,
                initial_fields_changed=fields,
                always=before[4],
                selective=after[4],
                first_input_delta=after[4]["first_input_tokens"] - before[4]["first_input_tokens"],
            )
        )
    return dict(
        n=len(output),
        improved=[r["case"] for r in output if r["selective"]["passed"] and not r["always"]["passed"]],
        regressed=[r["case"] for r in output if not r["selective"]["passed"] and r["always"]["passed"]],
        first_input_delta=sum(r["first_input_delta"] for r in output),
        rows=output,
    )


def text_pairs(batches):
    rows = []
    seen = set()
    for batch in batches:
        root = HERE / batch
        manifest = read(root / "manifest.json")
        assert manifest["backend"] == "mock" and manifest["model"] == "g1-qwen3vl-4b"
        assert manifest["max_turns"] == 6 and manifest["timeout_s"] == 60 and manifest["max_tokens"] == 400
        local = []
        for item in manifest["cases"]:
            assert item["instruction"] not in seen
            seen.add(item["instruction"])
            assert set(item["order"]) == set(compare_original.VERSIONS)
            for v in compare_original.VERSIONS:
                folder = root / item["name"] / v
                rec = compare_original.verdict(folder, item["instruction"], item["family"])
                local.append(dict(case=item["name"], family=item["family"], version=v, **rec))
        assert local == read(root / "comparison.json")["runs"]
        rows.extend(local)
    return {
        label: {
            v: compare_original.stats(
                [
                    r
                    for r in rows
                    if r["version"] == v and (r["family"] == "unavailable") == (label == "unavailable")
                ]
            )
            for v in compare_original.VERSIONS
        }
        for label in ("placement", "unavailable")
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--text", nargs="+", default=["frozen", "frozen_transfer"])
    parser.add_argument("--visual", nargs="+", default=["motion07", "unseen07", "free07"])
    parser.add_argument("--transfer", nargs="*", default=["transfer01"])
    parser.add_argument("--retest", nargs="*", default=["transfer04"])
    parser.add_argument("--paired", nargs="*", default=["paired01"])
    parser.add_argument("--height", nargs="*", default=["paired02"])
    parser.add_argument(
        "--always", nargs="*", default=["motion08", "unseen08", "free08", "transfer08", "paired08"]
    )
    parser.add_argument(
        "--latest", nargs="*", default=["motion09", "unseen09", "free09", "transfer09", "paired09"]
    )
    parser.add_argument("--triple", nargs="*", default=["triple01"])
    parser.add_argument("--output", type=Path, default=HERE)
    args = parser.parse_args()
    for batch in [
        *args.text,
        *args.visual,
        *args.transfer,
        *args.retest,
        *args.paired,
        *args.height,
        *args.always,
        *args.latest,
        *args.triple,
    ]:
        if Path(batch).name != batch or batch.startswith("."):
            parser.error("Use a single batch name relative to this run directory")
    args.output.mkdir(exist_ok=True, parents=True)
    text = text_pairs(args.text)
    summary = dict(scope="local_model_cartesian_mock_only", text_batches=args.text, text=text)
    summary["previous_text"] = text_pairs(["guarded", "guarded_transfer"])
    snapshots = []
    for batch in [*args.visual, *args.retest, *args.paired]:
        snapshots.append(read(HERE / batch / "snapshot.json")["sources"])
    assert all(table == snapshots[0] for table in snapshots)
    summary["source_snapshot"] = snapshots[0]
    for name, batch_set in (
        ("height", args.height),
        ("always", args.always),
        ("latest", args.latest),
        ("triple", args.triple),
    ):
        tables = [read(HERE / batch / "snapshot.json")["sources"] for batch in batch_set]
        if tables:
            assert all(t == tables[0] for t in tables)
            summary[name + "_snapshot"] = tables[0]
            summary[name + "_changed_from_control"] = [
                k for k, v in tables[0].items() if snapshots[0].get(k) != v
            ]
    for batch in args.text:
        build = read(HERE / batch / "manifest.json")["builds"]["current"]
        summary.setdefault("text_snapshot_matches", {})[batch] = all(
            build[k] == snapshots[0][k] for k in build if k in snapshots[0]
        )
    seen = set()
    for tag, batches in (
        ("before", ["motion05", "unseen02", "free01"]),
        ("after", args.visual),
        ("transfer", args.transfer),
        ("retest", args.retest),
        ("paired", args.paired),
        ("height", args.height),
        ("always", args.always),
        ("latest", args.latest),
        ("triple", args.triple),
    ):
        if not batches:
            continue
        rows, groups = [], []
        for batch in batches:
            results, views = visual(batch)
            rows.extend(results)
            if tag in ("always", "latest"):
                assert all(row["visual_captures"] for row in results)
                part = {
                    "motion": "基础",
                    "free": "无导轨",
                    "unseen": "换布局",
                    "transfer": "新组合",
                    "paired": "成对",
                }.get(batch.rstrip("0123456789"), batch)
                for view in views:
                    view["display_name"] = part + " · " + view["display_name"]
            groups.extend(views)
        for r in rows:
            assert r["run_id"] not in seen
            seen.add(r["run_id"])
        stats = pooled(rows)
        summary[tag] = dict(batches=batches, overall=stats, rows=rows)
        if tag in ("always", "latest", "triple"):
            summary[tag]["decision_costs"] = decision_costs(rows)
            summary[tag]["by_batch"] = {b: pooled([r for r in rows if r["batch"] == b]) for b in batches}
            summary[tag]["visual_captures"] = {
                k: sum(r["visual_captures"][k] for r in rows)
                for k in ("count", "stale", "retries", "failed")
            }
        print(
            tag,
            stats["positive_pass"],
            "/",
            stats["positive_n"],
            "positive,",
            stats["stop_pass"],
            "/",
            stats["negative_n"],
            "stop,",
            stats["requests"]["total"],
            "requests",
        )
        if tag == "before":
            continue
        decisions = dict(schema_version="g1-run-evaluation-v1", unique_runs=len(rows), groups=groups)
        name = "decisions" if tag == "after" else tag
        compare_original.save(args.output / (name + ".json"), decisions)
        (args.output / (name + ".html")).write_text(render(decisions), encoding="utf8")
    if args.always and args.latest:
        summary["context_comparison"] = compare_contexts(
            summary["always"]["rows"], summary["latest"]["rows"]
        )
    if args.triple and args.latest:
        summary["same_runtime_as_triple"] = summary["latest_snapshot"] == summary["triple_snapshot"]
    compare_original.save(args.output / "summary.json", summary)


if __name__ == "__main__":
    main()
