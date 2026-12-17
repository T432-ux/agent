"""Check the time base, stale descents, revoked motion, and actual final alignment."""

import argparse
from collections import Counter
import json
import lzma
import math
from pathlib import Path
import re

from rua_pairs import matched
from verify_rua_stream import ROOT, stats, ms, read, digest, fingerprint, check_restart
from verify_rua_slide import pack, store, ARCHIVE, physical, HOME, LO, HI, SPEED, angle

if not __debug__:
    raise RuntimeError("Assertions are required")

REPORT = ROOT / "docs/agent-rua/slide/moving"
MODES = ["stroke", "watch"]
EVENTS = [
    "still",
    "early_translation",
    "late_translation",
    "early_rotation",
    "late_rotation",
]


def displacement(r, start, now):
    def pose(t):
        return (r["initial"] if t == 0 else r["rows"][t - 1])["object"]

    initial = pose(start)
    final = pose(now)
    delta = math.dist(initial[:2], final[:2])
    yaw = abs(angle(initial[3] - final[3]))
    return dict(
        mm=round(delta * 1000, 4),
        deg=round(math.degrees(yaw), 4),
        stale=delta > 0.008 or yaw > math.radians(8),
    )


def check_change(test):
    a, n, lost, e = (test[k] for k in ("area", "seen", "lost", "extra"))
    assert 0 <= lost <= n <= a and a >= 100 and e >= 0
    assert test["changed"] is (max(lost, e) / a > 0.115)
    return test["changed"]


def check_timeline(r):
    previous = r["initial"]["hand"]
    assert math.dist(previous, HOME) < 0.001
    rows = r["rows"]
    assert 6 <= len(rows) == r["result"]["steps"] <= 420
    end = r["started"]
    for t, row in enumerate(rows):
        assert row["tick"] == t
        assert (
            end <= row["before"] <= row["exposed"] <= row["command"] <= row["finished"]
        )
        if t:
            assert row["before"] - rows[t - 1]["before"] >= 49_900_000
        end = row["finished"]
        assert re.fullmatch("[a-f0-9]{64}", row["view"])
        assert row["bottom"] <= row["object"][2] <= row["top"]
        assert all(math.isfinite(x) for x in row["hand"] + row["object"])
        for a, b, lo, hi, s in zip(row["action"], previous, LO, HI, SPEED, strict=True):
            assert lo <= a <= hi and abs(a - b) <= s + 1e-12
        previous = row["action"]
    assert r["ended"] >= end
    assert all(t["phase"] == "settle" and t["action"] == HOME for t in rows[-6:])
    assert all(t["phase"] != "settle" for t in rows[:-6])


def check_stroke(rows, d, s, *, park=False):
    k = d
    assert 1 <= s["ticks"] <= 50
    assert math.isclose(math.dist(s["start"], s["end"]), 0.005 * s["ticks"])
    for phase in ("lower", "push", "pause", "separate", "raise", "look"):
        if park and phase == "look":
            break
        first = k
        while k < len(rows) and rows[k]["phase"] == phase:
            k += 1
        assert k > first
        if phase == "push":
            assert k - first == s["ticks"]
            for j, row in enumerate(rows[first:k], 1):
                expected = [
                    a + (b - a) * j / s["ticks"]
                    for a, b in zip(s["start"], s["end"], strict=True)
                ]
                assert math.dist(row["action"][:2], expected) < 1e-9
                assert row["action"][2:] == [0.0235, 0.0, 0.0, s["yaw"], 0.008]
    return k


def score(case, r):
    check_timeline(r)
    mode = r["mode"]
    rows = r["rows"]
    outcome = physical(case, r)
    assert mode in MODES
    assert r["result"]["status"] in ("aligned", "uncertain", "budget")
    assert math.dist(case["start"][:2], r["initial"]["object"][:2]) < 0.001
    assert abs(angle(case["start"][2] - r["initial"]["object"][3])) < 0.01
    starts = 0
    revoked = []
    descents = []
    delays = []
    plans = r["plans"]
    first = 0
    for j, p in enumerate(plans):
        t = p["tick"]
        assert t == first and p["goal"] == plans[0]["goal"]
        assert all(
            abs(b - a - g) < 1e-8
            for a, b, g in zip(p["center"], p["goal"], p["gap"], strict=True)
        )
        if p["submitted"] is None:
            assert j == len(plans) - 1 and not p["polls"] and p["descent"] is None
            break
        starts += 1
        due = p["due"]
        assert t < due < len(rows) and due - t == len(p["polls"])
        assert rows[t]["exposed"] <= p["submitted"] <= rows[t]["command"]
        assert p["submitted"] <= p["started"] <= p["ready"] <= rows[due]["command"]
        assert all(
            x["phase"] == "wait" and x["action"] == rows[t]["action"]
            for x in rows[t:due]
        )
        delays.append(ms(p["ready"] - p["submitted"]))
        conflicts = [t + i for i, q in enumerate(p["polls"], 1) if check_change(q)]
        end = p["revoke"] if p["revoke"] is not None else p["descent"]
        if end is None:
            assert j == len(plans) - 1
            assert mode == "stroke" or not conflicts
            first = due
            break
        for k in range(due, end):
            assert rows[k]["phase"] == "hover"
            if check_change(rows[k]["check"]):
                conflicts.append(k)
        actual = displacement(r, t, end)
        if p["revoke"] is not None:
            assert mode == "watch" and p["descent"] is None
            assert check_change(p["conflict"])
            if end > due:
                conflicts.append(end)
            else:
                assert p["conflict"] == p["polls"][end - t - 1]
            assert conflicts and min(conflicts) == end
            when = p["revoked_ns"]
            assert rows[end]["exposed"] <= when <= rows[end]["command"]
            k = max(due, end)
            while rows[k]["phase"] == "retreat":
                k += 1
            assert rows[k]["action"] == HOME
            while rows[k]["phase"] == "clear":
                k += 1
            first = k
            revoked.append(
                dict(
                    tick=end,
                    request=t,
                    while_planning=when < p["ready"],
                    after_exposure_ms=ms(when - rows[end]["exposed"]),
                    **actual,
                )
            )
        else:
            assert end > due and p["revoked_ns"] is None
            assert rows[end]["check"] == p["final_view"]
            if check_change(p["final_view"]):
                conflicts.append(end)
            assert mode == "stroke" or not conflicts
            first = check_stroke(rows, end, p["plan"])
            descents.append(dict(tick=end, request=t, **actual))
    assert all(q["phase"] == "home" for q in rows[first:-6])
    assert starts <= 8 and len(descents) == r["result"]["contacts"] <= 5
    if outcome["claimed"]:
        assert plans and plans[-1]["submitted"] is None
        assert (
            math.hypot(*plans[-1]["gap"]) <= 0.0055 and abs(plans[-1]["turn"]) <= 0.102
        )
    times = [ms(b["before"] - a["before"]) for a, b in zip(rows, rows[1:])]
    delay = None
    kick = case["impulse_at"]
    if kick is not None and revoked and revoked[0]["tick"] > kick:
        delay = ms(
            next(p["revoked_ns"] for p in plans if p["revoke"] is not None)
            - rows[kick]["command"]
        )
    return dict(
        case=case["name"],
        event=case["event"],
        shape=case["shape"],
        status=r["result"]["status"],
        reason=r["result"]["reason"],
        steps=len(rows),
        **outcome,
        descents=descents,
        revoked=revoked,
        revoked_any=bool(revoked),
        stale_any=any(d["stale"] for d in descents),
        no_descent=not descents,
        job_ms=delays,
        intervention_to_revoke_ms=delay,
        compute=stats(ms(q["finished"] - q["before"]) for q in rows),
        late_frames=sum(q["finished"] - q["before"] > 50_000_000 for q in rows),
        dt=stats(times),
        duration_ms=ms(r["ended"] - r["started"]),
        fps=round(1000 * (len(rows) - 1) / sum(times), 3),
    )


def totals(rows):
    return dict(
        n=len(rows),
        **{
            k: sum(r[k] for r in rows)
            for k in (
                "complete",
                "physical",
                "false_confirmation",
                "grounded",
                "stale_any",
                "no_descent",
                "revoked_any",
                "late_frames",
                "steps",
            )
        },
        status=dict(Counter(v["status"] for v in rows)),
        planning=stats(d for r in rows for d in r["job_ms"]),
        polling=stats(v["after_exposure_ms"] for r in rows for v in r["revoked"]),
        waiting=sum(v["while_planning"] for r in rows for v in r["revoked"]),
        times=stats(r["duration_ms"] for r in rows),
        freq=stats(r["fps"] for r in rows),
        latency=stats(r["intervention_to_revoke_ms"] for r in rows),
        wrong_revoke=sum(not v["stale"] for r in rows for v in r["revoked"]),
        revoked=sum(len(r["revoked"]) for r in rows),
        strokes=sum(len(r["descents"]) for r in rows),
    )


def canonical(x):
    if isinstance(x, dict):
        return {
            k: canonical(v)
            for k, v in x.items()
            if k
            not in (
                "started",
                "ready",
                "submitted",
                "revoked_ns",
                "simulation_ms",
                "before",
                "exposed",
                "command",
                "finished",
                "ended",
            )
        }
    if isinstance(x, list):
        return [canonical(v) for v in x]
    return x


def check(report, simulate=False):
    book = read(report / "protocol.json")
    study = read(report / "study.json")
    assert set(book["batches"]) == {"dev", "new"}
    assert study["schema"] == "rua-moving-1"
    assert study["archive"] == fingerprint(report / ARCHIVE)
    assert study["protocol"] == digest(book)
    version = book["batches"]["dev"]["version"]
    for key, sha in version["sources"].items():
        assert not Path(key).is_absolute() and ".." not in Path(key).parts
        assert fingerprint(ROOT / key) == sha
    assert (
        version["hz"],
        version["period_ns"],
        version["max_steps"],
        version["max_contacts"],
        version["max_plans"],
    ) == (20, 50000000, 420, 5, 8)
    assert all(
        version[k] == v
        for k, v in dict(
            center_mm=8, yaw_deg=8, stale_mm=8, stale_deg=8, lift_mm=10, stable_frames=6
        ).items()
    )
    if simulate:
        from rua_moving.experiment import manifest, run, cv2

        cv2.setNumThreads(1)
    results = {}
    shapes = set()
    with lzma.open(report / ARCHIVE, "rt") as f:
        for name, group in book["batches"].items():
            assert (
                group["version"] == version
                and group["modes"] == MODES
                and group["split"] == name
            )
            if simulate:
                assert group == manifest(name)
            n = 2 if name == "dev" else 8
            slots = Counter((c["shape"], c["event"]) for c in group["cases"])
            outlines = {digest(c["boxes"]) for c in group["cases"]}
            assert len(outlines) == n and not shapes & outlines
            shapes |= outlines
            assert len(slots) == n * 5 and set(slots.values()) == {1}
            assert Counter(k[1] for k in slots) == {e: n for e in EVENTS}
            saved = []
            by = {m: [] for m in MODES}
            for i, c in enumerate(group["cases"]):
                split, index, records = json.loads(f.readline())
                assert (split, index) == (name, i)
                assert [r["mode"] for r in records] == (
                    MODES if i % 2 == 0 else MODES[::-1]
                )
                assert records[0]["initial"] == records[1]["initial"]
                assert records[0]["rows"][0]["view"] == records[1]["rows"][0]["view"]
                event = c["event"]
                assert c["impulse_at"] == (
                    None
                    if event == "still"
                    else (0 if event.startswith("early") else 7)
                )
                for r in records:
                    by[r["mode"]].append(score(c, r))
                    if simulate:
                        again = run(c, r["mode"], prior=r, pace=False)
                        assert canonical(again) == canonical(r), (name, i, r["mode"])
                saved.append(records)
                if simulate:
                    print("Replayed", name, i, flush=True)
            check_restart(saved, study["restarts"][name])
            comparisons = {
                k: matched(*[{r["case"]: r[k] for r in rows} for rows in by.values()])
                for k in ("complete", "stale_any")
            }
            results[name] = dict(
                rows=by,
                comparisons=comparisons,
                conditions={
                    e: {
                        m: totals([r for r in rows if r["event"] == e])
                        for m, rows in by.items()
                    }
                    for e in EVENTS
                },
                disturbed={
                    m: totals([r for r in rows if r["event"] != "still"])
                    for m, rows in by.items()
                },
                summary={m: totals(rows) for m, rows in by.items()},
            )
        assert not f.read(1)
    return dict(study=digest(study), batches=results)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--pack-root", type=Path)
    ap.add_argument("--tag", default="a")
    ap.add_argument("--simulate", action="store_true")
    a = ap.parse_args()
    if a.pack_root:
        pack(a.pack_root, a.report, a.tag, schema="rua-moving-1")
    result = check(a.report, a.simulate)
    if a.pack_root:
        store(a.report / "summary.json", result)
    assert result == read(a.report / "summary.json")
    for split, x in result["batches"].items():
        for method, s in x["summary"].items():
            print(
                split,
                method,
                {k: v for k, v in s.items() if isinstance(v, int)},
                s["freq"],
            )


if __name__ == "__main__":
    main()
