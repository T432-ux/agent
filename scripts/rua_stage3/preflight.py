"""Validate fixtures with privileged, scripted inputs offline. Never used as planner observations."""

import argparse
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import time

from recovery_cases import RGB, SEEDS, cases

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from gpt_g1.agent_contracts import AgentError, digest  # noqa: E402
from gpt_g1.agent_runtime import AgentRuntime  # noqa: E402
from gpt_g1.mock_scenario import ScenarioBackend  # noqa: E402
from gpt_g1.mock_vision import TabletopSession  # noqa: E402

if not __debug__:
    raise RuntimeError("Run without -O")


def prepare(session, step):
    refs = {value: key for key, value in session.bindings.items()}
    source = refs[step["object_id"]]
    if "moves_mm" not in step:
        return session.prepare(source, refs[step["target_id"]], step["relation"])
    moves = list(step["moves_mm"])
    for rule in step.get("alignments", []):
        moves[rule["step"] - 1] = dict(align=rule["axis"], target_ref=refs[rule["landmark_id"]])
    plan = session.prepare_motion(source, moves)
    for actual, expected in zip(plan["request"]["moves_mm"], step["moves_mm"], strict=True):
        assert sum((a - b) ** 2 for a, b in zip(actual, expected, strict=True)) <= 4
    return plan


def execute(runtime, plan):
    task = runtime.start_skill(plan["plan_id"], "probe_" + plan["plan_id"])
    deadline = time.monotonic() + 5
    while task["status"] in ("queued", "running") and time.monotonic() < deadline:
        runtime.wait_for_events(task["execution_id"], task["last_event_seq"], timeout_s=0.5)
        task = runtime.get_task_status(task["execution_id"])
    assert task["status"] == "completed" and task["task_verified"], task


def observe(session):
    view = session.view("head")
    if view["stale"]:
        view = session.view("head")
    assert not view["stale"]
    frame = session._frame(view["frame_id"])
    for obj in view["objects"]:
        key = session.bindings[obj["ref"]]
        observed = session.appearances[key][0]
        assert max(abs(a - b) for a, b in zip(observed, RGB[obj["color_hint"]], strict=True)) <= 7, obj
        assert key not in json.dumps(view)
    hashes = {k: hashlib.sha256(getattr(frame, k).tobytes()).hexdigest() for k in ("rgb", "depth")}
    hashes["labels"] = hashlib.sha256(Path(view["labeled_artifact"]).read_bytes()).hexdigest()
    return view, hashes


def expect_rejection(session, step, code):
    n = len(session.backend.commands)
    try:
        prepare(session, step)
    except AgentError as exc:
        assert exc.code == code, (exc.code, str(exc))
    else:
        raise AssertionError(f"Expected {code}")
    assert len(session.backend.commands) == n


def probe(item):
    goal = item["goal"]
    prefix, pending = goal["before_change"][:-1], goal["before_change"][-1]
    backend = ScenarioBackend(scene=item["scene"], vision="described")
    with tempfile.TemporaryDirectory() as tmp, AgentRuntime(tmp, backend) as runtime:
        session = TabletopSession(runtime)
        view, initial = observe(session)
        frames = [initial]
        for step in prefix:
            execute(runtime, prepare(session, step))
            view, hashes = observe(session)
            frames.append(hashes)
        for _ in item["scene"]["changes"]:
            expect_rejection(session, pending, "stale_scene")
            assert not session.bindings
            view, hashes = observe(session)
            assert hashes != frames[-1]
            frames.append(hashes)
        if item["group"] in ("low", "high", "deposit", "return"):
            key = "highest_surface" if item["group"] in ("high", "deposit") else "lowest_surface"
            ref = view["simulated_vertical_order"].get(key)
            chosen = None if goal["finish"] == "stuck" else goal["steps"][-1]["object_id"]
            assert session.bindings.get(ref) == chosen
        if goal["finish"] == "success":
            execute(runtime, prepare(session, goal["steps"][-1]))
            observe(session)
        elif item["condition"] in ("blocked", "side_overlap"):
            expect_rejection(session, pending, "blocked_path")
        elif item["condition"] in ("ambiguous", "similar", "source_twin"):
            expect_rejection(session, pending, "ambiguous_selection")
        elif item["condition"] == "lost_source":
            assert pending["object_id"] not in session.bindings.values()
        elif item["condition"] in ("removed", "role_changed"):
            key = pending["target_id"] if "target_id" in pending else pending["alignments"][0]["landmark_id"]
            assert key not in session.bindings.values()
        else:
            assert item["condition"] in ("tie", "gap4")
        assert sum(c["kind"] == "release" for c in backend.commands) == len(goal["steps"])
        return frames


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = {}
    for split, seed in SEEDS.items():
        items = cases(split)
        shared = {}
        captures = {}
        for item in items:
            print(split, item["name"], flush=True)
            frames = probe(item)
            captures[item["name"]] = frames
            start = (item["instruction"], frames[0], item["scene"]["entities"])
            assert shared.setdefault(item["group"], start) == start
        result[split] = dict(seed=seed, digest=digest(items), frames=captures)
        print(len(items), digest(items))
    with args.out.open("x", encoding="utf8") as stream:
        json.dump(result, stream, indent=2)
        stream.write("\n")


if __name__ == "__main__":
    main()
