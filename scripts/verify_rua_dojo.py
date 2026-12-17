"""Verify public control traces and keep official RoboDojo outcomes separate.

The optional policy replay reads only saved public frames and robot state,
with the original local model responses. It never reassigns native rewards.
"""

import argparse
from collections import Counter, deque
from hashlib import sha256
import json
import lzma
import math
from pathlib import Path
import re
import sys

from rua_dojo.protocol import PINS, REV, ROOT, digest, files, read
from rua_revision import checkpoint
from rua_dojo.records import capture, slots, check_failure
from verify_rua_stream import stats, ms

if not __debug__:
    raise RuntimeError("Do not disable verification")
REPORT = ROOT / "docs/agent-rua/dojo"
ARCHIVE = "policy.jsonl.xz"
CAMERAS = {"cam_head", "cam_left_wrist", "cam_right_wrist"}
MEASURED = {"arm_joint_state": 6, "ee_joint_state": 1, "ee_pose": 7}


def check_result(result):
    actual = result["details"]
    n = result["eval_time"]
    assert type(n) is int and n >= 0 and set(actual) == {str(i) for i in range(n)}
    results = [actual[str(i)] for i in range(n)]
    assert all(
        type(x["success"]) is bool
        and type(x["layout_id"]) is int
        and x["layout_id"] >= 0
        for x in results
    )
    assert len({x["layout_id"] for x in results}) == n
    assert all(
        0 <= x["score"] <= 1 and (not x["success"] or x["score"] == 1) for x in results
    )
    successes = sum(x["success"] for x in results)
    value = sum(x["score"] for x in results)
    assert math.isclose(result["success_rate"], successes / (n or 1))
    assert math.isclose(result["score"], 100 * value / (n or 1), abs_tol=1e-8)
    return results


def channels(data, *, observed):
    expected = {
        side + "_" + k: d
        for side in ("left", "right")
        for k, d in MEASURED.items()
        if observed or k != "ee_pose"
    }
    assert data.keys() == expected.keys()
    for key, dim in expected.items():
        values = data[key]
        assert (
            isinstance(values, list)
            and len(values) == dim
            and all(math.isfinite(x) for x in values)
        )
        if not observed and dim == 1:
            assert 0 <= values[0] <= 1


def colour_order(instruction, notes):
    """Read only public observations and the accepted execution order.

    This diagnostic is specific to colour names in bottom-to-top language
    and is never passed to the controller or native reward function.
    """
    if "bottom to top" not in instruction.lower():
        return None
    from rua_dojo.readout import swatch, WHEEL

    wanted = re.findall(
        r"\b(?:" + "|".join(sorted(WHEEL, key=len, reverse=True)) + r")\b",
        instruction.lower(),
    )
    if not 2 <= len(wanted) <= 4:
        return None
    items = next((x["surfaces"] for x in notes if x["event"] == "initial"), {})
    plan = next((x for x in notes if x["event"] == "program"), None)
    seen = {k: swatch(m["hue"]) for k, m in items.items()}
    moved = [] if plan is None else [seen[k] for k in plan["order"]]
    possible = all(seen and list(seen.values()).count(x) == 1 for x in wanted)
    return dict(
        wanted=wanted,
        visible=seen,
        selected=moved,
        available=possible,
        matched=(plan is not None and plan["operation"] == "T" and moved == wanted),
    )


def check_episode(rows):
    assert rows
    previous = -1
    captures = 0
    notes = []
    motion = []
    traces = []
    inference = []
    messages = []
    for tick, r in enumerate(rows):
        assert r["tick"] == tick
        assert previous <= r["started"] <= r["decided"] <= r["done"]
        previous = r["done"]
        state = r["state"]
        channels(state, observed=True)
        assert r["images"].keys() == CAMERAS
        assert all(re.fullmatch(r"[0-9a-f]{64}", v) for v in r["images"].values())
        assert isinstance(r["instruction"], str)
        if not messages or messages[-1] != r["instruction"]:
            messages.append(r["instruction"])
        initial = tick == 0
        assert r["saved"] or (
            not initial
            and rows[tick - 1]["phase"] == r["phase"]
            and not r["terminal"]
            and not r["events"]
        )
        captures += int(r["saved"])
        if r["terminal"] is not None:
            assert (
                r["terminal"] in ("finished", "stopped")
                and r["action"] is None
                and tick == len(rows) - 1
            )
        else:
            command = r["action"]
            channels(command, observed=False)
            delta = []
            for side in ("left", "right"):
                k = side + "_arm_joint_state"
                dif = max(abs(x - y) for x, y in zip(state[k], command[k], strict=True))
                assert dif <= 0.1250001
                delta.append(dif)
            assert min(delta) <= 1e-7
            motion.append(max(delta))
        if not initial:
            traces.append(ms(r["decided"] - r["started"]))
        for event in r["events"]:
            assert event["tick"] == tick
            if event["event"] in ("decision", "review"):
                q = event["response"]
                assert initial
                if event["event"] == "decision":
                    assert not inference
                else:
                    assert len(inference) == 1 and notes[-1]["event"] == "conflict"
                    assert q["sent"] >= inference[0]["end"]
                    assert q["image_sha256"] == inference[0]["image_sha256"]
                    assert q["request_sha256"] != inference[0]["request_sha256"]
                assert (
                    r["started"] <= q["sent"] <= q["first"] <= q["end"] <= r["decided"]
                )
                assert 0 < q["output_tokens"] <= 14 and q["input_tokens"] > 0
                assert all(
                    re.fullmatch(r"[0-9a-f]{64}", q[k])
                    for k in ("image_sha256", "request_sha256")
                )
                inference.append(q)
            notes.append(event)
    end = rows[-1]
    reason = [e["reason"] for e in notes if e["event"] == "reason"]
    if end["terminal"] == "finished":
        assert inference and notes[-1]["event"] in ("finish_hold", "finish_stack")
    if end["terminal"] == "stopped":
        assert reason
    return dict(
        steps=len(motion),
        snapshots=captures,
        terminal=end["terminal"] or "environment_end",
        reason=reason[-1] if reason else None,
        phase=end["phase"],
        instructions=messages,
        proposal=inference[0]["text"] if inference else None,
        revision=inference[1]["text"] if len(inference) == 2 else None,
        model_calls=len(inference),
        inference_ms=ms(inference[-1]["end"] - inference[0]["sent"])
        if inference
        else None,
        first_policy_ms=ms(rows[0]["done"] - rows[0]["started"]),
        control_ms=stats(traces),
        control_interval_ms=stats(
            ms(b["started"] - a["started"]) for a, b in zip(rows[1:], rows[2:])
        ),
        colour_order=colour_order(messages[0], notes),
        elapsed_ms=ms(end["done"] - rows[0]["started"]),
        max_delta=max(motion, default=0.0),
        events=dict(Counter(e["event"] for e in notes)),
        lifts=sum(
            e.get("elevated", False) and e.get("seen", False)
            for e in notes
            if e["event"] == "lift"
        ),
    )


def grade(plan, result, episodes):
    assert plan["repos"] == PINS and plan["assets"] == REV
    assert plan["control"] == "joint" and plan["env"] == "arx_x5"
    assert plan["endpoint"] == checkpoint.spec(plan["profile"])
    check_placement(plan)
    sim = plan["software"]["simulator"]
    if plan["engine"] == "reference-5.1":
        assert sim["dists"]["isaacsim"].startswith("5.1.0")
        assert "external_build" not in sim
    else:
        assert plan["engine"] == "compat-6.0.1"
        assert sim["external_build"].startswith("6.0.1-") and sim["lab"] == "0.54.3"
        assert sim["experience"] == "isaacsim.exp.base.python.kit"
        if "local_materials" in sim:
            from rua_kit_cache.materials import ASSETS, BASE

            spec = sim["local_materials"]
            assert sim["unified_memory"] in ("0", "1")
            assert spec["assets"] == ASSETS and spec["prefix"] == BASE
            assert set(spec["code"]) == {
                "materials.py",
                "launch.sh",
                "exts/rua.materials/config/extension.toml",
                "exts/rua.materials/rua/materials/__init__.py",
            }
            for rel, expected in spec["code"].items():
                assert (
                    sha256(
                        (ROOT / "scripts/rua_kit_cache" / rel).read_bytes()
                    ).hexdigest()
                    == expected
                )
        assert all(
            len(bytes.fromhex(v)) == 32 for v in sim["standalone_files"].values()
        )
    expected = set(range(len(plan["layouts"])))
    assert len(set(plan["layouts"])) == len(expected)
    dev = set(plan["development_ids"])
    assert dev <= expected
    rows = check_result(result)
    by_id = {r["layout_id"]: r for r in rows}
    examined = [
        check_failure(x, rows[i], i) if isinstance(x, dict) else check_episode(x)
        for i, x in enumerate(episodes)
    ]
    # Without a unique alignment (unstable layout or client restart), keep the
    # policy attempts separate. No dropping or guessing an episode identity.
    aligned = (
        [r["layout_id"] for r in rows] == list(range(len(rows)))
        and len(examined) == len(rows)
        and all(
            ("error" in r) == ("service_error" in x)
            for r, x in zip(rows, examined, strict=True)
        )
    )
    if aligned:
        for record, diagnosis in zip(rows, examined, strict=True):
            diagnosis.update(
                layout=record["layout_id"],
                native=record["success"],
                partial_credit=record["score"],
            )

    def summarize(ids):
        selected = [by_id[i] for i in sorted(ids) if i in by_id]
        n = len(selected)
        count = sum(r["success"] for r in selected)
        data = dict(
            requested=len(ids),
            observed=n,
            success=count,
            percent=round(100 * count / n, 3) if n else None,
            score=round(100 * sum(r["score"] for r in selected) / n, 3) if n else None,
            missing=sorted(ids - by_id.keys()),
        )
        if aligned:
            subset = [x for x in examined if x["layout"] in ids]
            data.update(
                false_finish=sum(
                    x["terminal"] == "finished" and not x["native"] for x in subset
                ),
                stages=dict(Counter(x["phase"] for x in subset if not x["native"])),
                reasons=dict(
                    Counter(
                        x["reason"] or x["terminal"] for x in subset if not x["native"]
                    )
                ),
                inference_ms=stats(x["inference_ms"] for x in subset),
                first_policy_ms=stats(x["first_policy_ms"] for x in subset),
                calls=sum(x["model_calls"] for x in subset),
                service_errors=sum("service_error" in x for x in subset),
                revised=sum(x["revision"] is not None for x in subset),
                revised_success=sum(
                    x["revision"] is not None and x["native"] for x in subset
                ),
                order_n=sum(x["colour_order"] is not None for x in subset),
                unique_colours=sum(
                    int(x["colour_order"]["available"])
                    for x in subset
                    if x["colour_order"]
                ),
                matched_order=sum(
                    int(x["colour_order"]["matched"])
                    for x in subset
                    if x["colour_order"]
                ),
                handoffs=sum(x["events"].get("handoff", 0) for x in subset),
                exposure_moves=sum(x["events"].get("seek", 0) for x in subset),
                corrected=sum(x["events"].get("rebind", 0) for x in subset),
                step_interval_ms=stats(
                    x["control_interval_ms"].get("p50") for x in subset
                ),
                steps=stats(x["steps"] for x in subset),
            )
        return data

    return dict(
        version=digest(plan),
        engine=plan["engine"],
        task=plan["task"],
        model=plan["profile"],
        seed=plan["seed"],
        dev=summarize(dev),
        new=summarize(expected - dev),
        requested=summarize(expected),
        extra=sorted(by_id.keys() - expected),
        aligned=aligned,
        official=result,
        attempts=examined,
    )


def replay(path, model, rows, adapter="AgentRUA"):
    """Recalculate requests and actions. Images are needed at visual events only."""
    sys.path[:0] = [
        str(ROOT / p) for p in ("src", "scripts/rua_stream", "scripts/rua_transfer")
    ]
    import numpy as np
    import cv2
    from rua_dojo.agent import serial

    if adapter == "AgentFeedback":
        from rua_dojo_follow.agent import Controller
        from rua_dojo_follow.controls import packet
    else:
        assert adapter == "AgentRUA"
        from rua_dojo.agent import Controller
        from rua_dojo.intent import packet

    cv2.setNumThreads(1)
    q = deque(
        (e["event"], e["response"])
        for r in rows
        for e in r["events"]
        if e["event"] in ("decision", "review")
    )

    def decide(rgb, items, words, profile, style="menu"):
        body, photo = packet(rgb, items, words, profile, style=style)
        raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        role, reply = q.popleft()
        assert role == ("decision" if style == "menu" else "review")
        assert [photo, sha256(raw).hexdigest()] == [
            reply["image_sha256"],
            reply["request_sha256"],
        ]
        return reply

    class Replay(Controller):
        def sample(self, obs):
            assert obs["vision"] and rows[self.t]["saved"]
            self.snapshots.add(self.t)

        def record(self, row):
            origin = rows[self.t]
            recorded = json.loads(json.dumps(row, default=serial, allow_nan=False))
            for k in (
                "tick",
                "phase",
                "instruction",
                "saved",
                "state",
                "events",
                "action",
                "terminal",
            ):
                assert recorded[k] == origin[k], (path, self.t, k)
            if origin["saved"]:
                assert row["images"] == origin["images"]

    def review(*args):
        return decide(*args, style="review" if adapter == "AgentFeedback" else "tags")

    agent = Replay(model, path, decide=decide, reconsider=review)
    for r in rows:
        vision = {}
        if r["saved"]:
            with np.load(path / f"rgb-{r['tick']:04d}.npz", allow_pickle=False) as data:
                assert set(data.files) == CAMERAS
                for name in CAMERAS:
                    frame = data[name]
                    assert frame.shape == (480, 640, 3) and frame.dtype == np.uint8
                    vision[name] = {"color": frame}
        agent.step(dict(state=r["state"], instruction=r["instruction"], vision=vision))
    assert not q


def check_placement(plan):
    if "tensor_placement" in plan:
        from rua_kit_cache.placement import placement

        opts = plan["tensor_placement"]
        sim = plan["software"]["simulator"]
        assert "local_materials" in sim and sim["unified_memory"] == "0"
        assert plan["profile"] in ("27b", "fast")
        assert opts == placement(opts["cpu_blocks"])


def check_runtime(original, amended):
    """Only a declared cache location and memory allocation mode may change."""
    from copy import deepcopy

    check_placement(amended)
    if original == amended:
        return
    candidate = deepcopy(amended)
    sim = candidate["software"]["simulator"]
    assert "local_materials" in sim and sim["unified_memory"] in ("0", "1")
    if "local_materials" not in original["software"]["simulator"]:
        del sim["local_materials"], sim["unified_memory"]
    if "tensor_placement" not in original:
        candidate.pop("tensor_placement", None)
    assert candidate == original


def check_resume(history, plan, official, episodes):
    """Verify that native scores and control traces survive every restart."""
    assert len(episodes) == len(plan["layouts"])
    assert len(history["parts"]) == len(history["checkpoints"]) + 1
    assert len(set(history["parts"])) == len(history["parts"])
    assert all(re.fullmatch("[a-z0-9-]+", s) for s in history["parts"])
    assert re.fullmatch(r"[A-Za-z0-9_-]+", history["run"])
    assert set(history.get("runtime", {})) <= set(history["parts"][1:])
    for amended in history.get("runtime", {}).values():
        check_runtime(plan, amended["protocol"])
    assert [r["layout_id"] for r in check_result(official)] == list(
        range(len(episodes))
    )
    start = 0
    summary = []
    for tag, attempt in zip(history["parts"][:-1], history["checkpoints"], strict=True):
        assert tag == attempt["source"]
        before = attempt["before"]
        assert (
            before["run_id"] == history["run"] and before["task_name"] == plan["task"]
        )
        assert before["policy_name"] == plan.get("adapter", "AgentRUA")
        assert before["config_name"] == plan["env"]
        assert (
            before["eval_seed"] == plan["seed"]
            and before["additional_info"] == plan["profile"]
        )
        assert not before["abandoned_layout_ids"] and not before["unstable_layout_ids"]
        n = len(check_result(attempt["official"]))
        assert start <= n < len(episodes) and n - start == attempt["count"]
        assert before["completed_layout_ids"] == list(range(n))
        expected = {str(i): official["details"][str(i)] for i in range(n)}
        assert attempt["official"]["details"] == before["details"] == expected
        assert before["success_nums"] == sum(t["success"] for t in expected.values())
        assert before["fail_nums"] == n - before["success_nums"]
        assert math.isclose(
            before["total_score"], sum(t["score"] for t in expected.values())
        )
        assert attempt["prefix"] == [digest(r) for r in episodes[start:n]]
        partial = attempt["interrupted"]
        item = dict(source=tag, completed=n, interrupted_steps=0)
        if partial:
            attempt_row = check_episode(partial)
            item.update(
                interrupted_steps=attempt_row["steps"],
                interrupted_phase=attempt_row["phase"],
                interrupted_proposal=attempt_row["proposal"],
            )
        summary.append(item)
        start = n
    return summary


def local(name, folder, bench):
    plan = read(folder / "protocol.json")
    p = plan["protocol"]
    adapter = p.get("adapter", "AgentRUA")
    assert adapter in ("AgentRUA", "AgentFeedback")
    assert name == folder.name
    run = (folder / "run_id").read_text().strip()
    assert re.fullmatch("[A-Za-z0-9_-]+", run)
    assert p["profile"] == read(folder / "bound.json")["profile"]
    assert re.fullmatch(r"\w+", p["task"]) and p["profile"] in checkpoint.PROFILES
    target = (
        bench
        / "eval_result/RoboDojo"
        / p["task"]
        / adapter
        / "arx_x5"
        / f"{p['seed']}_{p['profile']}"
        / run
    )
    official = read(target / "_result.json")
    if "tensor_placement" in p:
        assert read(folder.parent / (name + "-placement.json")) == p["tensor_placement"]
    episodes = [capture(f) for f in slots(folder)]
    raw = [name, plan, official, episodes]
    if (folder / "continuation.json").exists():
        continuation = read(folder / "continuation.json")
        assert continuation["run"] == run
        raw.append(continuation)
    return raw


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--local-root", type=Path)
    ap.add_argument("--bench", type=Path)
    ap.add_argument("--inspect", nargs="+")
    ap.add_argument("--pack", nargs="+")
    ap.add_argument("--current", nargs="+")
    ap.add_argument("--replay", nargs="*")
    a = ap.parse_args()
    if a.inspect and a.pack:
        ap.error("Choose either local inspection or packing")
    if (a.inspect or a.pack) and (not a.local_root or not a.bench):
        ap.error("Need both local policy runs and simulator results")
    if a.replay is not None and not a.local_root:
        ap.error("Replay needs the saved raw RGB snapshots")
    groups = a.inspect or a.pack
    target = a.report / ARCHIVE
    if groups:
        assert len(set(groups)) == len(groups) and all(
            re.fullmatch("[a-z0-9-]+", n) for n in groups
        )
        versions = a.current if a.current else groups
        study = dict(batches=groups, current=versions)
        if a.pack:
            a.report.mkdir(parents=True, exist_ok=True)
            with lzma.open(target, "xt", encoding="utf8", preset=4) as out:
                for name in groups:
                    entry = local(name, a.local_root / name, a.bench)
                    out.write(
                        json.dumps(
                            entry,
                            ensure_ascii=False,
                            allow_nan=False,
                            separators=(",", ":"),
                        )
                        + "\n"
                    )
            study.update(sha256=sha256(target.read_bytes()).hexdigest())
            with (a.report / "study.json").open("x") as f:
                json.dump(study, f, indent=2)
                f.write("\n")
    else:
        study = read(a.report / "study.json")
    assert set(study["current"]) <= set(study["batches"])
    if not a.inspect:
        assert sha256(target.read_bytes()).hexdigest() == study["sha256"]
    replay_set = set(study["current"] if a.replay == [] else a.replay or ())
    assert replay_set <= set(study["current"])
    results = {}

    def handle(entry, name):
        tag, lock, result, data, *history = entry
        assert len(history) <= 1
        assert name == tag and tag not in results and re.fullmatch("[a-z0-9-]+", tag)
        p = lock["protocol"]
        if tag in study["current"]:
            assert p["sources"] == files(p.get("adapter", "AgentRUA"))
        score = grade(p, result, data)
        if history:
            score["continuations"] = check_resume(history[0], p, result, data)
            if history[0].get("runtime"):
                score["runtime_changes"] = {}
                limits = (
                    [0] + [x["completed"] for x in score["continuations"]] + [len(data)]
                )
                for index, part in enumerate(history[0]["parts"]):
                    if part not in history[0]["runtime"]:
                        continue
                    changed = history[0]["runtime"][part]
                    # Validate every extra software and material fingerprint.
                    assert (
                        grade(changed["protocol"], result, [])["engine"]
                        == score["engine"]
                    )
                    bounds = limits[index : index + 2]
                    selected = [
                        v
                        for v in score["attempts"]
                        if bounds[0] <= v["layout"] < bounds[1]
                    ]
                    score["runtime_changes"][part] = dict(
                        registration=digest(changed),
                        start=bounds[0],
                        end_exclusive=bounds[1],
                        unified_memory=changed["protocol"]["software"]["simulator"][
                            "unified_memory"
                        ],
                        tensor_placement=changed["protocol"].get("tensor_placement"),
                        success=sum(r["native"] for r in selected),
                        observed=len(selected),
                    )
        results[name] = dict(registration=digest(lock), **score)
        if tag in replay_set:
            for i, rows in enumerate(data):
                if isinstance(rows, dict):
                    assert (
                        score["aligned"]
                        and score["attempts"][i]["service_error"] == rows
                    )
                    assert (
                        capture(a.local_root / tag / f"{i:03d}" / "policy.jsonl")
                        == rows
                    )
                    continue
                replay(
                    a.local_root / tag / f"{i:03d}",
                    p["profile"],
                    rows,
                    p.get("adapter", "AgentRUA"),
                )
        print(
            name,
            score["task"],
            score["engine"],
            "requested",
            score["requested"]["success"],
            "/",
            score["requested"]["observed"],
            "new",
            score["new"]["success"],
            "/",
            score["new"]["observed"],
            "missing",
            score["requested"]["missing"],
            "extras",
            score["extra"],
            "aligned",
            score["aligned"],
            flush=True,
        )

    if a.inspect:
        for n in study["batches"]:
            handle(local(n, a.local_root / n, a.bench), n)
        return
    with lzma.open(target, "rt", encoding="utf8") as src:
        for n in study["batches"]:
            handle(json.loads(src.readline(256 << 20)), n)
        assert not src.read(1)
    path = a.report / "summary.json"
    audit = dict(study=digest(study), runs=results)
    if a.pack:
        with path.open("x") as f:
            json.dump(audit, f, indent=2, ensure_ascii=False, allow_nan=False)
            f.write("\n")
    assert read(path) == audit
    print("Verified native success counts and public command evidence.")


if __name__ == "__main__":
    main()
