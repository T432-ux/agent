"""Validate observable decisions, command invalidation and the unmodified native judge."""

from collections import Counter, deque
import json
import math
from pathlib import Path
import re
import tempfile
from types import SimpleNamespace

from rua_dialog.protocol import sources, SWITCH
from rua_dialog.AgentDialog.stimulus import present
from rua_dojo.protocol import digest, PINS, read, REV, ROOT
from rua_dojo.readout import swatch
from rua_revision import checkpoint
from verify_rua_dojo import (
    check_episode,
    check_result,
    channels,
    colour_order,
    check_placement,
    replay,
    CAMERAS,
)
from verify_rua_stream import stats, ms

ARCHIVE = "dialogue.jsonl.xz"
REPORT = ROOT / "docs/agent-rua/dojo/dialog"

if not __debug__:
    raise RuntimeError("Run with normal assertions")


def load_lines(path):
    records = [json.loads(x) for x in path.read_bytes().splitlines()]
    assert records
    return records


def capture(root, bench, tag):
    assert re.fullmatch("[a-z0-9-]+", tag)
    d = root / tag
    lock = read(d / "protocol.json")
    p = lock["protocol"]
    assert p["profile"] == read(d / "bound.json")["profile"]
    assert p["reaction"] == read(d / "bound.json")["reaction"]
    if "tensor_placement" in p:
        assert read(root / (tag + "-placement.json")) == p["tensor_placement"]
    run = (d / "run_id").read_text().strip()
    assert re.fullmatch("[A-Za-z0-9_-]+", run)
    target = (
        bench
        / "eval_result/RoboDojo"
        / p["task"]
        / "AgentDialog"
        / "arx_x5"
        / (str(p["seed"]) + "_" + p["profile"])
        / run
    )
    official = read(target / "_result.json")
    turns = deque(load_lines(d / "user.jsonl"))
    episodes = []
    folders = sorted(d.glob("[0-9][0-9][0-9]"))
    for i, folder in enumerate(folders):
        assert folder.name == f"{i:03}"
        user = [turns.popleft()]
        assert user[0]["tick"] == 0
        if turns and turns[0]["tick"] != 0:
            user.append(turns.popleft())
        history = load_lines(folder / "supervisor.jsonl")
        parts = [load_lines(f) for f in sorted(folder.glob("part-*/policy.jsonl"))]
        episodes.append(dict(user=user, history=history, parts=parts))
    assert not turns
    return [tag, lock, official, episodes]


def check_inputs(p, history, turns):
    source = turns[0]["original"]
    assert history and all(r["original"] == source for r in turns)
    expected = []
    for t, r in enumerate(history):
        text = present(source, p["dialogue"], t)
        assert r["words"] == text
        if not t or text != history[t - 1]["words"]:
            expected.append(t)
    assert [u["tick"] for u in turns] == expected
    for t, b in zip(expected, turns, strict=True):
        curr = history[t]
        assert b["frame"] == curr["images"]["cam_head"]
        assert b["presented"] == curr["words"] and b["when"] <= curr["started"]
        if t:
            assert history[t - 1]["done"] <= b["when"]
    # This reads the public English instruction, never a simulator object ID.
    goal = colour_order(source, [])["wanted"]
    assert len(goal) == 3 and len(set(goal)) == 3
    if p["dialogue"] == "opposite":
        tokens = history[0]["words"].split("order of ")[1].split(", then")[0]
        assert tokens.replace(", and ", ", ").split(", ") == goal[::-1]
    if p["dialogue"] == "correct":
        assert colour_order(history[0]["words"], [])["wanted"] == [
            goal[0],
            goal[2],
            goal[1],
        ]
    return goal


def observed_order(rows):
    notes = rows[0]["events"]
    initial = next((e["surfaces"] for e in notes if e["event"] == "initial"), {})
    orders = [e for e in notes if e["event"] == "program"]
    if not orders or orders[0]["operation"] != "T":
        return []
    (step,) = orders
    return [swatch(initial[k]["hue"]) for k in step["order"]]


def history_check(p, h, parts):
    assert 1 <= len(parts) <= 2
    counts = [0] * len(parts)
    prior = -1
    movement = []
    for i, r in enumerate(h):
        assert r["tick"] == i and prior <= r["started"] <= r["decided"] <= r["done"]
        prior = r["done"]
        assert r["images"].keys() == CAMERAS
        assert all(re.fullmatch("[0-9a-f]{64}", x) for x in r["images"].values())
        channels(r["state"], observed=True)
        target = r["action"]
        if target is None:
            assert i == len(h) - 1 and r["terminal"] in ("stopped", "finished")
        else:
            channels(target, observed=False)
            assert not r["terminal"]
            delta = []
            for side in ("left", "right"):
                name = side + "_arm_joint_state"
                delta.append(
                    max(
                        abs(a - b)
                        for a, b in zip(r["state"][name], target[name], strict=True)
                    )
                )
            assert max(delta) <= 0.1250001 and min(delta) <= 1e-7
            if r["event"] == "freeze":
                assert all(v == r["state"][k] for k, v in target.items())
            if r["event"] == "withdraw":
                assert max(delta) <= 0.0840001 and all(
                    r["state"][s + "_ee_joint_state"][0] >= 0.98
                    for s in ("left", "right")
                )
            if max(delta) > 1e-7:
                movement.append(i)
        if r["event"] == "policy":
            idx = r["part"]
            assert 0 <= idx < len(parts) and counts[idx] == r["offset"]
            row = parts[idx][counts[idx]]
            assert row["started"] >= r["started"] and row["done"] <= r["decided"]
            assert all(
                row[k] == r[k] for k in ("images", "state", "action", "terminal")
            )
            assert row["instruction"] == r["words"] and row["phase"] == r["stage"]
            counts[idx] += 1
        else:
            assert r["event"] in ("stop", "freeze", "withdraw")
            if r["event"] == "stop":
                assert target is None
    assert counts == list(map(len, parts))
    return movement


def score(p, record, native):
    h, turns, parts = record["history"], record["user"], record["parts"]
    goal = check_inputs(p, h, turns)
    moves = history_check(p, h, parts)
    metrics = [check_episode(part) for part in parts]
    switch = len(turns) == 2
    refresh = len(parts) == 2
    frozen = any(r["event"] == "freeze" for r in h)
    delay = dispatch = decision = rebound = None
    variant = p["dialogue"]
    stale = sum(r.get("part") == 0 and r["words"] != turns[0]["presented"] for r in h)
    assert stale == 0
    if switch:
        assert variant in ("correct", "cancel")
        t = turns[-1]["tick"]
        assert t == SWITCH and len(parts[0]) == t
        rest = h[t:]
        assert rest[0]["event"] in ("stop", "freeze")
        delay = ms(rest[0]["decided"] - turns[1]["when"])
        decision = ms(rest[0]["decided"] - rest[0]["started"])
        assert all(r["event"] == "policy" and r["part"] == 0 for r in h[:t])
        if not frozen:
            assert len(rest) == 1 and rest[0]["action"] is None and not refresh
        else:
            assert variant == "correct" and p["reaction"] == "refresh"
            assert all(r["stage"] == "approach" for r in h[:t])
            assert rest[0]["event"] == "freeze" and rest[0]["action"] is not None
            assert all(r.get("part") != 0 for r in rest)
            k = len(rest) - len(parts[1]) if refresh else len(rest)
            assert all(
                r["event"] == "withdraw" or (r["event"] == "stop" and r is rest[-1])
                for r in rest[1:k]
            )
            if refresh:
                assert all(r.get("part") == 1 for r in rest[k:])
                rebound = ms(rest[k]["started"] - turns[1]["when"])
                fresh = next((r for r in rest[k:] if r["tick"] in moves), None)
                if fresh:
                    dispatch = ms(fresh["decided"] - turns[1]["when"])
            assert not native["success"] or refresh
        if variant == "cancel":
            assert rest[0]["reason"] == "User requested a stop"
    else:
        assert not refresh and not frozen and len(h) == len(parts[0])
        if variant in ("correct", "cancel"):
            assert len(h) <= SWITCH
    end = h[-1]
    steps = sum(r["action"] is not None for r in h)
    assert steps <= 400
    goal_final = observed_order(parts[-1])
    true = native["success"]
    return dict(
        layout=native["layout_id"],
        native=true,
        partial=native["score"],
        goal=goal,
        initial=observed_order(parts[0]),
        final=goal_final,
        delivered=switch,
        frozen=frozen,
        refreshed=refresh,
        recovered=refresh and true,
        correct_order=goal_final == goal and (variant != "correct" or refresh),
        stale_actions=stale,
        first_step=bool(moves),
        steps=steps,
        withdraw=sum(r["event"] == "withdraw" for r in h),
        suppressed=switch and end["event"] == "stop" and steps == SWITCH,
        false_finish=end["terminal"] == "finished" and not true,
        first_phase=metrics[0]["phase"],
        reason=end.get("reason") or metrics[-1]["reason"],
        terminal=end["terminal"] or "environment_end",
        pre_contact=all(r["phase"] == "approach" for r in parts[0][:SWITCH])
        and len(parts[0]) >= SWITCH,
        requests=sum(r["model_calls"] for r in metrics),
        segment_status=[r["terminal"] for r in metrics],
        user_to_guard_ms=delay,
        guard_ms=decision,
        new_view_ms=rebound,
        new_action_ms=dispatch,
        response_ms=ms(h[0]["decided"] - h[0]["started"]),
        elapsed_ms=ms(end["done"] - h[0]["started"]),
    )


def aggregate(rows):
    summary = dict(
        n=len(rows),
        score=round(100 * sum(r["partial"] for r in rows) / len(rows), 3)
        if rows
        else None,
    )
    for k in (
        "native",
        "delivered",
        "frozen",
        "refreshed",
        "recovered",
        "correct_order",
        "stale_actions",
        "first_step",
        "suppressed",
        "false_finish",
        "pre_contact",
        "requests",
    ):
        summary[k] = sum(r[k] for r in rows)
    for k in (
        "user_to_guard_ms",
        "guard_ms",
        "new_view_ms",
        "new_action_ms",
        "response_ms",
        "elapsed_ms",
        "steps",
        "withdraw",
    ):
        summary[k] = stats(r[k] for r in rows)
    summary["reasons"] = dict(
        Counter(r["reason"] or r["terminal"] for r in rows if not r["native"])
    )
    return summary


def replay_supervisor(path, p, record):
    from rua_dialog.supervisor import Supervisor
    from rua_dojo.agent import serial

    pieces = deque(record["parts"])
    for i, rows in enumerate(pieces):
        replay(path / f"part-{i}", p["profile"], rows, "AgentFeedback")

    # Each child has just been validated on the saved RGB. Now rerun its
    # enclosing supervisor on the measured joint values at every tick.
    def factory(release, folder):
        assert release == p["profile"]
        part = pieces.popleft()
        child = SimpleNamespace(t=0, terminal=None)

        def step(obs):
            r = part[child.t]
            assert r["instruction"] == obs["instruction"] and r["state"] == obs["state"]
            child.phase = r["phase"]
            child.terminal = r["terminal"]
            child.t += 1
            return r["action"]

        child.step = step
        return child

    with tempfile.TemporaryDirectory() as tmp:
        robot = Supervisor(p["profile"], Path(tmp), p["reaction"], factory=factory)
        results = []
        robot.record = results.append
        for r in record["history"]:
            robot.step(dict(state=r["state"], instruction=r["words"], vision={}))
            row = json.loads(json.dumps(results[-1], allow_nan=False, default=serial))

            def omit(x):
                return {
                    k: v
                    for k, v in x.items()
                    if k not in ("images", "started", "decided", "done")
                }

            assert omit(row) == omit(r)
    assert not pieces


def grade(data, root=None):
    name, lock, official, records = data
    p = lock["protocol"]
    assert (
        p["adapter"] == "AgentDialog"
        and p["engine"] == "compat-6.0.1"
        and p["schema"] == "rua-dialog-1"
    )
    assert (
        p["control"] == "joint"
        and p["env"] == "arx_x5"
        and p["task"] == "stack_blocks_by_language"
    )
    assert p["sources"] == sources() and p["assets"] == REV and p["repos"] == PINS
    assert p["switch"] == SWITCH and p["reaction"] in ("brake", "refresh")
    assert p["endpoint"] == checkpoint.spec(p["profile"])
    check_placement(p)
    outcomes = check_result(official)
    assert [r["layout_id"] for r in outcomes] == list(range(len(records)))
    assert len(outcomes) == len(p["layouts"]) == len(set(p["layouts"])) and all(
        "error" not in x for x in outcomes
    )
    rows = []
    for i, (record, outcome) in enumerate(zip(records, outcomes, strict=True)):
        try:
            rows.append(score(p, record, outcome))
            if root:
                replay_supervisor(root / name / f"{i:03}", p, record)
        except Exception as exc:
            raise RuntimeError(f"Check {name}/{i:03}") from exc
    dev = p["development_ids"]
    assert dev == list(range(len(dev))) and len(dev) <= len(rows)
    return dict(
        registered=digest(lock),
        profile=p["profile"],
        variant=p["dialogue"],
        reaction=p["reaction"],
        seed=p["seed"],
        all=aggregate(rows),
        dev=aggregate(rows[: len(dev)]),
        other=aggregate(rows[len(dev) :]),
        rows=rows,
    )


def compare(results, plans, pairs):
    changes = {}
    for left, right in pairs:
        a, b = (plans[k] for k in (left, right))
        diff = {k for k in a.keys() | b.keys() if a.get(k) != b.get(k)}
        assert diff and diff <= {"dialogue", "reaction", "endpoint", "profile"}
        assert len(diff - {"endpoint"}) == 1
        first, second = (results[k]["rows"] for k in (left, right))
        assert [r["goal"] for r in first] == [r["goal"] for r in second]
        bins = Counter(
            f"{int(x['native'])}{int(y['native'])}"
            for x, y in zip(first, second, strict=True)
        )
        n = bins["01"] + bins["10"]
        edge = min(bins["01"], bins["10"])
        exact = min(1.0, 2 * sum(math.comb(n, i) for i in range(edge + 1)) / (2**n))
        changes[left + "/" + right] = dict(
            n=len(first),
            bins=dict(bins),
            delta_pp=round(100 * (bins["01"] - bins["10"]) / len(first), 4),
            paired_p=exact,
        )
    return changes


def main():
    from rua_intervention_report import run_report

    run_report(
        __doc__,
        REPORT,
        ARCHIVE,
        "dialogue.json",
        capture,
        grade,
        compare,
        (
            "n",
            "native",
            "correct_order",
            "delivered",
            "suppressed",
            "frozen",
            "refreshed",
            "recovered",
            "stale_actions",
            "false_finish",
        ),
    )


if __name__ == "__main__":
    main()
