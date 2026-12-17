"""Recompute push outcomes without loading a simulator. Optional full physical replay."""

import argparse
from collections import Counter
from datetime import datetime
import json
import lzma
import math
from pathlib import Path
import re

from rua_runs import restarts, store
from verify_rua_stream import ROOT, stats, read, fingerprint, digest, check_restart

if not __debug__:
    raise RuntimeError("Verification needs assertions")

REPORT = ROOT / "docs/agent-rua/slide"
ARCHIVE = "contacts.jsonl.xz"
MODES = ["center", "repeat", "preview", "feedback"]
HOME = [0.0, -0.212, 0.155, 0.0, 0.0, 0.0, 0.052]
SPEED = [0.014, 0.014, 0.010, 0.09, 0.09, 0.09, 0.009]
LO = [-0.31, -0.238, 0.019, -math.pi / 6, -math.pi / 6, -math.pi / 2, 0.007]
HI = [0.31, 0.238, 0.23, math.pi / 6, math.pi / 6, math.pi / 2, 0.054]


def angle(x):
    return (x + math.pi) % (2 * math.pi) - math.pi


def physical(c, r):
    """Score only from held-out geometry, actual hand, and every substep's lift extrema."""
    rows = r["rows"]
    x, y, yaw = c["goal"]
    last = rows[-6:]
    assert len(last) == 6
    error = max(math.dist(t["object"][:2], (x, y)) for t in last)
    turn = max(abs(angle(t["object"][3] - yaw)) for t in last)
    settled = all(
        abs(t["object"][2] - c["height"] / 2) < 0.0015
        and t["object"][4] > 0.997
        and math.dist(t["hand"], HOME) < 0.003
        for t in last
    )
    lift = max(t["top"] for t in rows) - r["initial"]["object"][2]
    grounded = lift <= 0.010
    ok = settled and grounded and error <= 0.008 and turn <= math.radians(8)
    claimed = r["result"]["status"] == "aligned"
    return dict(
        position_mm=round(error * 1000, 4),
        yaw_deg=round(math.degrees(turn), 4),
        max_rise_mm=round(lift * 1000, 4),
        settled=settled,
        grounded=grounded,
        physical=ok,
        claimed=claimed,
        complete=ok and claimed,
        false_confirmation=claimed and not ok,
    )


def audit_controls(r):
    rows = r["rows"]
    assert 6 <= len(rows) == r["result"]["steps"] <= 420
    assert r["result"]["status"] in ("uncertain", "budget", "aligned")
    assert r["elapsed_ms"] > 0
    previous = r["initial"]["hand"]
    assert math.dist(previous, HOME) < 0.001
    for t in rows:
        assert len(t["object"]) == 5 and len(t["hand"]) == len(t["action"]) == 7
        assert all(math.isfinite(x) for x in t["object"] + t["hand"])
        assert math.isfinite(t["bottom"]) and math.isfinite(t["top"])
        assert t["bottom"] <= t["object"][2] <= t["top"]
        for a, b, s, lo, hi in zip(t["action"], previous, SPEED, LO, HI, strict=True):
            assert lo <= a <= hi and abs(a - b) <= s + 1e-12
        previous = t["action"]
    assert all(t["action"] == HOME and t["phase"] == "settle" for t in rows[-6:])
    inspections = r["result"]["observations"]
    first = 0
    pushes = 0
    prior = None
    for v in inspections:
        assert first == v["tick"] < len(rows)
        assert re.fullmatch("[0-9a-f]{64}", v["shot"]) and v["view_ms"] >= 0
        assert prior is None or prior == v["goal"]
        prior = v["goal"]
        assert all(
            abs(b - a - d) < 1e-9
            for a, b, d in zip(v["center"], v["goal"], v["gap"], strict=True)
        )
        if "plan" not in v:
            assert v is inspections[-1]
            break
        pushes += 1
        s = v["plan"]
        count = s["ticks"]
        assert 1 <= count <= 50 and math.isclose(
            math.dist(s["start"], s["end"]), 0.005 * count
        )
        if r["mode"] in ("repeat", "center"):
            assert v["estimate"] == {}
        else:
            m = v["estimate"]
            assert (
                m["candidates"] > 0 and m["simulation_ms"] > 0 and m["local_steps"] > 0
            )
        # A stroke is registered only after close-range approach. A remeasure
        # cannot be used until the closed fingers have left the camera region.
        for phase in ("hover", "lower", "push", "pause", "separate", "raise", "look"):
            begin = first
            while first < len(rows) and rows[first]["phase"] == phase:
                first += 1
            assert first > begin
            if phase == "push":
                assert first - begin == count
                for j, row in enumerate(rows[begin:first], 1):
                    a = row["action"]
                    expect = [
                        v0 + j / count * (v1 - v0)
                        for v0, v1 in zip(s["start"], s["end"], strict=True)
                    ]
                    assert math.dist(a[:2], expect) < 1e-10 and a[2:] == [
                        0.0235,
                        0.0,
                        0.0,
                        s["yaw"],
                        0.008,
                    ]
    assert pushes <= (5 if r["mode"] in ("feedback", "repeat") else 1)
    assert all(t["phase"] == "home" for t in rows[first:-6])
    if r["result"]["status"] == "aligned":
        latest = inspections[-1]
        assert (
            math.hypot(*latest["gap"]) <= 0.0055
            and abs(latest["turn"]) <= 0.102
            and "plan" not in latest
        )
    return pushes


def score(c, r):
    assert r["mode"] in MODES
    first = r["initial"]["object"]
    assert (
        math.dist(first[:2], c["start"][:2]) < 0.001
        and abs(angle(first[3] - c["start"][2])) < 0.01
    )
    n = audit_controls(r)
    result = physical(c, r)
    obs = r["result"]["observations"]
    return result | dict(
        name=c["name"],
        shape=c["shape"],
        steps=len(r["rows"]),
        status=r["result"]["status"],
        reason=r["result"]["reason"],
        pushes=n,
        seen=len(obs),
        duration_ms=r["elapsed_ms"],
        simulation_ms=[
            e["estimate"]["simulation_ms"] for e in obs if e.get("estimate")
        ],
        initial_view=obs[0]["shot"] if obs else None,
    )


def aggregate(rows):
    return dict(
        n=len(rows),
        totals={
            k: sum(x[k] for x in rows)
            for k in (
                "physical",
                "claimed",
                "complete",
                "grounded",
                "false_confirmation",
            )
        },
        statuses=dict(Counter(x["status"] for x in rows)),
        shapes={
            k: [
                sum(x["complete"] for x in rows if x["shape"] == k),
                sum(x["shape"] == k for x in rows),
            ]
            for k in sorted({x["shape"] for x in rows})
        },
        timing=stats(t for x in rows for t in x["simulation_ms"]),
        **{
            k: stats(x[k] for x in rows)
            for k in (
                "steps",
                "pushes",
                "position_mm",
                "yaw_deg",
                "duration_ms",
                "max_rise_mm",
            )
        },
    )


def pack(root, report, tag, *, schema="rua-slide-1"):
    protocol = read(root / f"protocol-{tag}.json")
    report.mkdir(exist_ok=False)
    store(report / "protocol.json", protocol)
    path = report / ARCHIVE
    evidence = {}
    with lzma.open(path, "xt", encoding="utf8", preset=4) as f:
        for split, m in protocol["batches"].items():
            folder = root / f"{split}-{tag}"
            assert read(folder / "manifest.json") == m
            evidence[split] = restarts(folder)
            for i in range(len(m["cases"])):
                r = read(folder / f"{i:03}" / "record.json")
                f.write(
                    json.dumps(
                        [split, i, r],
                        ensure_ascii=False,
                        separators=(",", ":"),
                        allow_nan=False,
                    )
                    + "\n"
                )
    store(
        report / "study.json",
        dict(
            schema=schema,
            protocol=digest(protocol),
            restarts=evidence,
            archive=fingerprint(path),
        ),
    )


def stripped(x):
    """The simulator, commands and measurements must repeat. Wall-clock time can vary."""
    if isinstance(x, list):
        return list(map(stripped, x))
    if isinstance(x, dict):
        return {
            k: stripped(v)
            for k, v in x.items()
            if k not in ("view_ms", "elapsed_ms", "simulation_ms")
        }
    return x


def check(report, simulate):
    study = read(report / "study.json")
    plan = read(report / "protocol.json")
    assert set(plan["batches"]) == {"dev", "new"} and study["schema"] == "rua-slide-1"
    assert datetime.fromisoformat(plan["date"]).utcoffset().total_seconds() == 0
    path = report / ARCHIVE
    assert study["protocol"] == digest(plan) and study["archive"] == fingerprint(path)
    version = plan["batches"]["dev"]["version"]
    assert (
        version["hz"],
        version["step_seconds"],
        version["max_steps"],
        version["max_contacts"],
    ) == (20, 0.002, 420, 5)
    assert (
        version["center_mm"],
        version["yaw_deg"],
        version["lift_mm"],
        version["stable_frames"],
    ) == (8, 8, 10, 6)
    for filename, expected in version["sources"].items():
        assert not Path(filename).is_absolute() and ".." not in Path(filename).parts
        assert fingerprint(ROOT / filename) == expected
    if simulate:
        from rua_slide.experiment import manifest, run, cv2

        cv2.setNumThreads(1)
    output = {}
    shapes = set()
    with lzma.open(path, "rt") as f:
        for name, group in plan["batches"].items():
            assert (
                group["version"] == version
                and group["modes"] == MODES
                and name == group["split"]
            )
            if simulate:
                assert group == manifest(name)
            cases = group["cases"]
            assert (
                len({c["name"] for c in cases})
                == len(cases)
                == {"dev": 10, "new": 32}[name]
            )
            footprints = {digest(c["boxes"]) for c in cases}
            assert (
                len(footprints) == {"dev": 2, "new": 4}[name]
                and not shapes & footprints
            )
            shapes |= footprints
            by_mode = {k: [] for k in MODES}
            saved = []
            for i, c in enumerate(cases):
                key, index, records = json.loads(f.readline())
                assert (key, index) == (name, i)
                assert [r["mode"] for r in records] == MODES[i % 4 :] + MODES[: i % 4]
                saved.append(records)
                for r in records:
                    assert r["initial"] == records[0]["initial"]
                    metrics = score(c, r)
                    if simulate:
                        again = run(c, r["mode"])
                        assert stripped(r) == stripped(again), (key, index, r["mode"])
                    by_mode[r["mode"]].append(metrics)
                assert len({rows[-1]["initial_view"] for rows in by_mode.values()}) == 1
            check_restart(saved, study["restarts"][name])
            pairs = {}
            last = by_mode["feedback"]
            for key, rows in by_mode.items():
                if key != "feedback":
                    pairs[key] = dict(
                        gained=[
                            a["name"]
                            for a, b in zip(rows, last, strict=True)
                            if not a["complete"] and b["complete"]
                        ],
                        lost=[
                            a["name"]
                            for a, b in zip(rows, last, strict=True)
                            if a["complete"] and not b["complete"]
                        ],
                    )
            output[name] = dict(
                rows=by_mode,
                pairs=pairs,
                summary={k: aggregate(v) for k, v in by_mode.items()},
            )
        assert f.read(1) == ""
    return dict(study=digest(study), batches=output)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--pack-root", type=Path)
    ap.add_argument("--tag", default="a")
    ap.add_argument("--simulate", action="store_true")
    a = ap.parse_args()
    if a.pack_root:
        pack(a.pack_root, a.report, a.tag)
    result = check(a.report, a.simulate)
    if a.pack_root:
        store(a.report / "summary.json", result)
    assert result == read(a.report / "summary.json")
    for label, table in result["batches"].items():
        for k, q in table["summary"].items():
            print(label, k, q["n"], q["totals"], q["timing"])


if __name__ == "__main__":
    main()
