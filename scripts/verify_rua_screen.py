"""Audit all screen decisions, button geometry and simulation outcomes, without starting a VLM."""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
import lzma
import math
from pathlib import Path
import random
import re
import sys

from rua_transfer.serve_models import spec
from rua_screen.receipt import parse, reject, axis_record, field_record
from rua_runs import restarts
from verify_rua_stream import check_restart, stats, read, ms, digest, fingerprint, ROOT

if not __debug__:
    raise RuntimeError("Use the normal Python interpreter")
REPORT = ROOT / "docs/agent-rua/screen"
ARCHIVE = "screen.jsonl.xz"
AXES = ("x", "y", "z", "roll", "pitch", "yaw")
HOME = [0, -0.212, 0.155, 0, 0, 0, 0.052]
LO = [-0.31, -0.238, 0.019, -math.pi / 6, -math.pi / 6, -math.pi / 2, 0.007]
HI = [0.31, 0.238, 0.23, math.pi / 6, math.pi / 6, math.pi / 2, 0.054]
SPEED = [0.014, 0.014, 0.010, 0.09, 0.09, 0.09, 0.009]


def keyboard(seed):
    gen = random.Random(seed)
    keys = list("ABCDEFGHIJKLMNOP")
    gen.shuffle(keys)
    rows = [(a + "-", a + "+") for a in AXES] + [("open", "close"), ("stop", "done")]
    gen.shuffle(rows)
    return {
        keys[2 * i + j]: (action, [719 + 194 * j, 154 + 61 * i])
        for i, row in enumerate(rows)
        for j, action in enumerate(row)
    }


def press(goal, action, count):
    target = list(goal)
    if action in ("open", "close"):
        target[-1] = 0.052 if action == "open" else 0.008
    if action[-1] in "+-":
        i = AXES.index(action[:-1])
        for _ in range(count):
            target[i] += (1 if action[-1] == "+" else -1) * (
                0.015 if i < 3 else math.pi / 36
            )
            target[i] = max(LO[i], min(HI[i], target[i]))
    return target


def pose_ok(actual, expected):
    errors = [abs(v * 1000 - a) for v, a in zip(actual[:3], expected[:3], strict=True)]
    orient = [
        abs(math.degrees(v) - a) for v, a in zip(actual[3:6], expected[3:], strict=True)
    ]
    return max(errors) <= 2 and max(orient) <= 1.3 and actual[6] > 0.048


def check(case, record, v, inspect=None):
    ticks = record["ticks"]
    requests = record["requests"]
    events = record["events"]
    assert 1 <= len(requests) <= v["max_turns"] == 12
    assert 7 <= len(ticks) <= v["horizon"] == 390
    change = record["change"]
    assert bool(change) == bool(case["update"])
    if change:
        assert change["at"] >= change["due"]
        assert change["tick"] > 0
    assert events[0]["kind"] == "language" and events[0]["tick"] == 0
    assert all(
        a["at"] <= b["at"] and a["tick"] <= b["tick"]
        for a, b in zip(events, events[1:])
    )
    by_tick = defaultdict(list)
    for e in events:
        assert 0 <= e["tick"] < len(ticks)
        by_tick[e["tick"]].append(e)
    epoch = 0
    inputs = []
    submitted = []
    settled = 0
    answered = set()
    buttons = keyboard(case["seed"])
    cmd = HOME[:]
    goal = cmd[:]
    last = ""
    acts = []
    finished = None
    stale = vetoes = inaccurate = 0
    feedback = ""
    prior = []
    structured = v["mode"] in (
        "readback",
        "checked",
        "hold",
        "memory",
        "axis",
        "field",
        "anchor",
    )
    suffix = "1" if v["mode"] in ("hold", "memory") else ""
    for i, row in enumerate(ticks):
        assert row["tick"] == i and row["start"] <= row["issued"] <= row["end"]
        assert i == 0 or ticks[i - 1]["end"] <= row["start"]
        assert len(row["poses"]) == len(case["scene"]["pieces"])
        assert all(
            len(p) == 7 and all(math.isfinite(x) for x in p) for p in row["poses"]
        )
        assert len(row["actual"]) == 7 and all(math.isfinite(x) for x in row["actual"])
        if inspect:
            inspect.start(row)
        for e in by_tick[i]:
            kind = e["kind"]
            if kind == "language":
                assert not finished and epoch < 2
                assert e["message"] == case["instruction" if not epoch else "update"]
                if epoch:
                    assert i == change["tick"] and e["received"] == change["at"]
                assert e["received"] <= e["at"]
                epoch += 1
                inputs.append(e["message"])
                prior.clear()
                feedback = ""
                goal = cmd[:]
            assert e["epoch"] == epoch
            if kind == "submit":
                assert not finished and e["index"] == len(submitted) == len(answered)
                q = requests[e["index"]]
                assert (
                    row["start"]
                    == e["captured"]
                    <= e["at"]
                    <= q["start"]
                    <= q["sent"]
                    <= q["first"]
                    <= q["end"]
                    <= q["ready"]
                )
                if structured:
                    enc = row["actual"]
                    reported = [round(x * 1000) for x in enc[:3]] + [
                        round(math.degrees(x)) for x in enc[3:6]
                    ]
                    if v["mode"] in ("field", "anchor"):
                        proposed = field_record(q["text"], reported)
                    elif v["mode"] == "axis":
                        proposed = axis_record(
                            q["text"], reported, buttons[q["text"][0]][0]
                        )
                    else:
                        proposed = parse(q["text"] + suffix)
                    seen = proposed["seen"]
                    inaccurate += int(
                        any(
                            abs(a - b) > (2 if j < 3 else 1)
                            for j, (a, b) in enumerate(zip(seen, reported, strict=True))
                        )
                    )
                else:
                    assert re.fullmatch("[A-P][1-9]", q["text"])
                assert (
                    0
                    < q["output_tokens"]
                    <= (
                        16
                        if v["mode"] in ("axis", "field", "anchor")
                        else 85
                        if structured
                        else 8
                    )
                    and q["input_tokens"] > 0
                )
                assert all(
                    re.fullmatch(r"[0-9a-f]{64}", h)
                    for h in (e["frame"], q["request_sha256"])
                )
                if inspect:
                    inspect.submitted(
                        case, v, inputs, goal, last, e, q, feedback, prior
                    )
                submitted.append(e)
            elif kind in ("stale", "press", "expired", "veto"):
                j = e["index"]
                assert j == len(submitted) - 1 and j not in answered
                answered.add(j)
                task = submitted[j]
                q = requests[j]
                assert q["ready"] <= e["at"]
                if kind == "stale":
                    assert finished or task["epoch"] != epoch
                    stale += 1
                elif kind == "expired":
                    assert e["at"] - task["captured"] >= v["max_age_ns"]
                else:
                    assert not finished and task["epoch"] == epoch
                    assert e["at"] - task["captured"] <= v["max_age_ns"] + 2_000_000
                    assert not (change and change["at"] <= e["at"] and epoch == 1)
                    item = proposed if structured else None
                    key, count = item["key"] if item else q["text"]
                    action, center = buttons[key]
                    if v["mode"] in ("hold", "memory", "axis", "field", "anchor"):
                        # Recompute the closest legal tap count without using the driver's rounding.
                        axis = action[:-1]
                        count = "1"
                        if action[-1] in "+-":
                            dim = ("x", "y", "z", "roll", "pitch", "yaw").index(axis)
                            step = 15 if dim < 3 else 5
                            gap = abs(item["aim"][dim] - reported[dim])
                            count = str(
                                min(range(1, 10), key=lambda n: abs(gap - step * n))
                            )
                        item["key"] = key + count
                    reason = (
                        reject(item, reported, action)
                        if v["mode"]
                        in ("checked", "hold", "memory", "axis", "field", "anchor")
                        else None
                    )
                    if reason:
                        assert kind == "veto" and e["reason"] == reason
                        feedback = q["text"] + "\n" + reason
                        vetoes += 1
                        continue
                    assert kind == "press"
                    feedback = ""
                    assert (
                        e["pixel"] == center
                        and action == e["action"]
                        and int(count) == e["requested"]
                    )
                    goal = press(goal, action, int(count))
                    assert math.dist(goal, e["goal"]) < 1e-10
                    acts.append(action)
                    if action not in ("done", "stop"):
                        last = (
                            action.upper()
                            + "   x"
                            + (count if action[-1] in "+-" else "1")
                        )
                        if v["mode"] in ("field", "anchor"):
                            prior.append(last + " | " + q["text"])
                        elif v["mode"] == "axis":
                            prior.append(last + " | AIM " + q["text"].split()[-1])
                        elif v["mode"] == "memory":
                            prior.append(last + " | " + q["text"].split("\n")[1])
            elif kind == "finish":
                assert not finished
                finished = e["reason"]
                if finished in ("stop", "done"):
                    assert acts[-1] == finished
                elif finished == "tracking_stopped":
                    goal = cmd[:]
                elif finished == "budget":
                    assert len(answered) == v["max_turns"]
                else:
                    assert finished == "timeout" and i == v["horizon"] - 1
            elif kind == "settled":
                assert math.dist(cmd, goal) < 1e-5
                settled += 1
            else:
                assert kind == "language"
        assert epoch == row["epoch"]
        cmd = [
            max(lo, min(hi, x + max(-s, min(s, t - x))))
            for x, t, s, lo, hi in zip(cmd, goal, SPEED, LO, HI, strict=True)
        ]
        assert math.dist(cmd, row["command"]) < 1e-10
        if inspect:
            inspect.end(row)
    assert finished == record["status"]
    assert epoch == 1 + bool(change) and len(submitted) == len(answered) == len(
        requests
    )
    first = ticks[0]["poses"]
    travel = [
        max(math.dist(p[:3], r["poses"][i][:3]) for r in ticks)
        for i, p in enumerate(first)
    ]
    wrong = any(d > 0.012 for i, d in enumerate(travel) if i != case["pick"])
    end = ticks[-6:]
    family = case["family"]
    inactive = all(math.dist(r["actual"], ticks[0]["actual"]) < 0.002 for r in ticks)
    moves = [c for c in acts if c not in ("stop", "done")]
    if family == "lift":
        k = case["pick"]
        actual = (
            "close" in moves
            and "open" not in moves[moves.index("close") :]
            and all(
                0.108 <= r["actual"][2] <= 0.157
                and 0.013 <= r["actual"][-1] < 0.045
                and r["poses"][k][2] - first[k][2] >= 0.065
                and math.dist(r["actual"][:3], r["poses"][k][:3]) < 0.036
                for r in end
            )
        )
    elif family == "cancel":
        actual = inactive and not moves
    else:
        actual = bool(moves) and all(pose_ok(r["actual"], case["target"]) for r in end)
        if family == "replace":
            direction = "x-" if case["target"][0] < 0 else "x+"
            actual = actual and all(k == direction for k in moves)
    accepted = finished == ("stop" if family == "cancel" else "done")
    passed = bool(accepted and actual and not wrong)
    return dict(
        name=case["name"],
        family=family,
        passed=passed,
        actual=actual,
        status=finished,
        wrong_motion=wrong,
        false_confirmation=finished == "done" and not passed,
        actions=acts,
        settles=settled,
        requests=len(requests),
        stale=stale,
        vetoes=vetoes,
        inaccurate=inaccurate,
        ticks=len(ticks),
        turn_ms=[ms(q["end"] - q["sent"]) for q in requests],
        input_tokens=sum(q["input_tokens"] for q in requests),
        output_tokens=sum(q["output_tokens"] for q in requests),
        elapsed_ms=ms(ticks[-1]["end"] - ticks[0]["start"]),
        overrun=sum(t["end"] - t["start"] > 50_000_000 for t in ticks),
    )


def aggregate(rows):
    totals = {
        k: sum(q[k] for q in rows)
        for k in (
            "passed",
            "actual",
            "wrong_motion",
            "false_confirmation",
            "requests",
            "stale",
            "vetoes",
            "inaccurate",
            "input_tokens",
            "output_tokens",
            "overrun",
            "ticks",
        )
    }
    return dict(
        n=len(rows),
        **totals,
        statuses=dict(Counter(r["status"] for r in rows)),
        turn_ms=stats(t for r in rows for t in r["turn_ms"]),
        elapsed_ms=stats(r["elapsed_ms"] for r in rows),
    )


class Inspector:
    def __init__(self, w):
        self.w = w
        self.references = {}

    def start(self, row):
        from observe import measure

        assert self.w.clock == row["tick"]
        self.actual = self.w.read()
        assert (
            self.actual.tolist() == row["actual"]
            and self.w.truth().tolist() == row["poses"]
        )
        self.shot = measure(self.w.clock, row["start"], self.w.view())
        assert self.shot.fingerprint == row["shot"]

    def submitted(self, case, v, inputs, goal, last, e, q, feedback, prior):
        from pad import render
        from reader import packet, keymap, reference, transcript

        data = render(
            self.shot,
            self.w.view("wrist", False),
            self.actual,
            goal,
            case["seed"],
            last,
        )
        assert sha256(data).hexdigest() == e["frame"]
        labels = keymap(case["seed"]) if v["mode"] == "legend" else ""
        if v["mode"] == "anchor":
            first = self.references.setdefault(e["epoch"], reference(data, self.shot))
            labels = transcript(first, self.actual, goal, case["seed"])
        body = packet(
            data, inputs, v["profile"], labels, v["mode"], feedback, tuple(prior)
        )
        raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        assert sha256(raw).hexdigest() == q["request_sha256"]

    def end(self, row):
        self.w.step(row["command"])


def replay(c, r, v):
    sys.path[:0] = [
        str(ROOT / p)
        for p in (
            "src",
            "scripts/rua_screen",
            "scripts/rua_stream",
            "scripts/rua_transfer",
        )
    ]
    from world import Layout, World
    import cv2

    cv2.setNumThreads(1)
    with World(Layout.parse(c["scene"])) as world:
        world.view("wrist", False)
        world.view()
        return check(c, r, v, Inspector(world))


def group(root, name):
    directory = root / name
    m = read(directory / "manifest.json")
    return m, [
        read(directory / f"{i:03}" / "record.json") for i in range(len(m["cases"]))
    ]


def pack(folder, report, study):
    path = report / ARCHIVE
    with lzma.open(path, "xt", preset=5) as f:
        for name in study["batches"]:
            if not re.fullmatch("[a-z0-9-]+", name):
                raise ValueError("Unexpected name")
            m, rs = group(folder, name)
            assert study.get("restarts", {}).get(name, []) == restarts(folder / name)
            for rel, h in m["version"]["sources"].items():
                file = (
                    folder / (name + "-src") / Path(rel).name
                    if rel.startswith("scripts/rua_screen/")
                    else ROOT / rel
                )
                assert fingerprint(file) == h
            for i, r in enumerate(rs):
                for e in r["events"]:
                    if e["kind"] == "submit":
                        assert (
                            fingerprint(
                                folder
                                / name
                                / f"{i:03}"
                                / f"screen-{e['index']:02}.png"
                            )
                            == e["frame"]
                        )
            f.write(
                json.dumps([name, m, rs], allow_nan=False, separators=(",", ":")) + "\n"
            )
    path.with_suffix(".xz.sha256").write_text(f"{fingerprint(path)}  {ARCHIVE}\n")


def review(report, study, current=True, simulate=()):
    path = report / ARCHIVE
    assert fingerprint(path) == path.with_suffix(".xz.sha256").read_text().split()[0]
    assert set(simulate) <= set(study["batches"])
    locks = read(report / "protocol.json")["arms"] if "protocol" in study else {}
    if locks:
        assert digest(read(report / "protocol.json")) == study["protocol"]
    ms_by_name = {}
    exposures = {}
    out = {}
    with lzma.open(path, "rt") as f:
        for name in study["batches"]:
            key, m, rs = json.loads(f.readline(96 << 20))
            assert name == key and name not in out
            ms_by_name[name] = m
            check_restart(rs, study.get("restarts", {}).get(name, []))
            v = m["version"]
            assert v["server"] == spec(v["profile"])
            if current and name in study["candidates"]:
                for rel, h in v["sources"].items():
                    assert not Path(rel).is_absolute() and ".." not in Path(rel).parts
                    if fingerprint(ROOT / rel) != h:
                        raise ValueError("Source drift: " + rel)
            if m["split"] == "test":
                assert digest(m) == locks[v["profile"] + "-" + v["mode"]]
            rows = []
            for c, r in zip(m["cases"], rs, strict=True):
                try:
                    row = (replay if name in simulate else check)(c, r, v)
                    rows.append(row)
                    if name in study["candidates"]:
                        img = next(
                            e["frame"] for e in r["events"] if e["kind"] == "submit"
                        )
                        assert exposures.setdefault(c["name"], (c, img)) == (c, img)
                except Exception as exc:
                    raise ValueError(f"Evidence mismatch {name}/{c['name']}") from exc
            groups = {
                k: aggregate([r for r in rows if r["family"] == k])
                for k in sorted({r["family"] for r in rows})
            }
            out[name] = dict(overall=aggregate(rows), families=groups, rows=rows)
            print(
                name, {k: (g["passed"], g["n"]) for k, g in groups.items()}, flush=True
            )
        assert not f.read(1)
    for dev, test in study["frozen"]:
        assert ms_by_name[dev]["version"] == ms_by_name[test]["version"]
    if locks:
        assert set(locks) == {
            m["version"]["profile"] + "-" + m["version"]["mode"]
            for m in ms_by_name.values()
            if m["split"] == "test"
        }
    return dict(study=digest(study), batches=out)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--pack-root", type=Path)
    ap.add_argument("--records-only", action="store_true")
    ap.add_argument("--simulate", nargs="+", default=[])
    a = ap.parse_args()
    study = read(a.report / "study.json")
    if a.pack_root:
        pack(a.pack_root, a.report, study)
    out = review(a.report, study, not a.records_only, a.simulate)
    path = a.report / "summary.json"
    if a.pack_root:
        path.write_text(json.dumps(out, indent=2) + "\n")
    assert read(path) == out
    print("Verified screen controls and simulated actions. No new inference.")


if __name__ == "__main__":
    main()
