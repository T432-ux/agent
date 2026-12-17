"""Check paired visual preparation on archived sensors, without a model or a robot."""

import argparse
from dataclasses import replace
from datetime import datetime
from hashlib import sha256
import json
import lzma
from pathlib import Path
import random
import re
import sys

from rua_runs import store
import verify_rua_affordance as base
from verify_rua_stream import stats
from verify_rua_transfer import ROOT, digest, fingerprint, read

SOURCE = base.REPORT / "palette"
REPORT = ROOT / "docs/agent-rua/unified/desk/observe"
ACTORS = ("actions-dev-27b-a", "actions-transfer-27b-a")
METHODS = ("original", "shared", "advance")
LEAD = 300_000_000
AGE = 1_500_000_000
SEED = 547719
ARCHIVE = "measurements.jsonl.xz"

if not __debug__:
    raise RuntimeError("Run with assertions enabled")


def schedule():
    rng = random.Random(SEED)
    order = []
    for actor, size in zip(ACTORS, (14, 67), strict=True):
        for i in range(size):
            methods = list(METHODS)
            rng.shuffle(methods)
            order.append(dict(actor=actor, i=i, order=methods))
    rng.shuffle(order)
    return order


def check_timing(row, order, previous):
    t, outcomes = row["timing"], row["outputs"]
    assert set(t) == set(outcomes) == set(METHODS)
    assert isinstance(outcomes["original"], dict)
    assert outcomes["original"] == outcomes["shared"]
    assert set(outcomes["original"]) == {"measurement", "meta", "request", "failure"}
    for k in ("measurement", "meta", "request"):
        assert re.fullmatch("[a-f0-9]{64}", outcomes["original"][k])
    assert re.fullmatch("[a-f0-9]{64}", row["points"])
    for mode in order:
        a = t[mode]
        assert set(a) == {"start", "released", "ready", "end"}
        assert all(type(x) is int for x in a.values())
        start, ready, released, end = (
            a[k] for k in ("start", "ready", "released", "end")
        )
        assert previous <= start < ready <= end
        assert start <= released <= end
        if mode == "advance":
            assert released - start >= LEAD
            if outcomes[mode] is None:
                assert end - start > AGE
            else:
                assert max(released, ready) - start <= AGE
                assert outcomes[mode] == outcomes["original"]
        else:
            assert released == start
        previous = end
    return previous


def aggregate(rows):
    def elapsed(mode, start):
        return [(q["end"] - q[start]) / 1e6 for r in rows if (q := r["timing"][mode])]

    result = {}
    initial = elapsed("original", "released")
    for mode in METHODS:
        wait = elapsed(mode, "released")
        valid = [i for i, r in enumerate(rows) if r["outputs"][mode] is not None]
        result[mode] = dict(
            n=len(rows),
            identical=len(valid),
            expired=len(rows) - len(valid),
            wall_ms=stats(elapsed(mode, "start")),
            wait_ms=stats(wait),
            paired_saved_ms=stats([initial[i] - wait[i] for i in valid]),
            faster=sum(initial[i] > wait[i] for i in valid),
        )
    result["actual_lead_ms"] = stats(
        [
            (t["released"] - t["start"]) / 1e6
            for t in (r["timing"]["advance"] for r in rows)
        ]
    )
    return result


def rebuild(sensors, listing, episode, row):
    import numpy as np
    from rua_observe import latency as run

    public, tr, _ = episode
    raw = run.camera(sensors / listing["actor"] / f"{listing['i']:03}")
    frame = replace(raw, step=int(raw.step))
    assert frame.fingerprint == row["frame"]
    q = np.array(tr["controls"][9]["proprio"])
    words = public["instruction"]
    owned = run.Exposure(frame)
    original = frame.points()
    projected = owned.points()
    assert projected.dtype == original.dtype and projected.shape == original.shape
    assert original.tobytes() == projected.tobytes()
    assert sha256(projected.tobytes()).hexdigest() == row["points"]
    expected = row["outputs"]["original"]
    for observation in (frame, owned):
        assert run.describe(run.expose(observation, q, words, "27b", None)) == expected
    # The historical clock cannot be replayed. Verify the live template separately.
    obj = run.prepare(owned, q, "27b", None, 0, 0)
    assert run.describe(obj.bind(owned, q, words, "27b", None, 0, now=1)) == expected


def pack(folder, raw):
    store(folder / "protocol.json", read(raw / "protocol.json"))
    order = schedule()
    assert {f.name for f in raw.glob("[0-9]*.json")} == {
        f"{i:03}.json" for i in range(len(order))
    }
    out = folder / ARCHIVE
    with lzma.open(out, "xt", encoding="utf8", preset=3) as f:
        for i in range(len(order)):
            rec = read(raw / f"{i:03}.json")
            f.write(json.dumps(rec, separators=(",", ":"), allow_nan=False) + "\n")
    out.with_suffix(".xz.sha256").write_text(f"{fingerprint(out)}  {out.name}\n")


def verify(folder, source, sensors=None):
    reg = read(folder / "protocol.json")
    assert datetime.fromisoformat(reg["when"]).tzinfo
    plan = reg["plan"]
    assert (plan["seed"], plan["ahead_ns"], plan["max_age_ns"]) == (SEED, LEAD, AGE)
    assert plan["order"] == schedule() and set(plan["actors"]) == set(ACTORS)
    parent = read(source / "study.json")
    assert parent["schema"] == "rua-palette-1" and set(ACTORS) <= set(parent["current"])
    assert base.review(source, parent) == read(source / "summary.json")
    records = {}
    with lzma.open(source / base.ARCHIVE, "rt", encoding="utf8") as f:
        for line in f:
            name, m, _, eps = json.loads(line)
            if name not in ACTORS:
                continue
            assert digest(m) == plan["actors"][name]
            assert m["version"]["versions"] == plan["versions"]
            files = set(m["version"]["sources"]) - {"scripts/rua_palette/evaluate.py"}
            for part in ("unified", "viewpoint", "rim", "observe"):
                files |= {
                    str(p.relative_to(ROOT))
                    for p in (ROOT / f"scripts/rua_{part}").glob("*.py")
                }
            files |= {
                "scripts/rua_focus/experiment.py",
                "scripts/rua_desk/point.py",
                "scripts/rua_palette/controls.py",
            }
            assert all(re.fullmatch(r"(scripts|src)/[\w/]+\.py", k) for k in files)
            assert plan["sources"] == {k: fingerprint(ROOT / k) for k in files}
            assert len(eps) == (14 if name == ACTORS[0] else 67)
            records[name] = eps
    if sensors:
        sys.path[:0] = [
            str(ROOT / "scripts" / ("rua_" + n)) for n in ("affordance", "desk")
        ]
        from rua_observe import latency

        latency.suite.cv2.setNumThreads(1)
        assert latency.plan(sensors) == plan
    archive = folder / ARCHIVE
    assert (
        archive.with_suffix(".xz.sha256").read_text()
        == f"{fingerprint(archive)}  {archive.name}\n"
    )
    groups = {k: [] for k in (*ACTORS, "all")}
    previous = 0
    with lzma.open(archive, "rt", encoding="utf8") as f:
        for listing in plan["order"]:
            row = json.loads(f.readline())
            actor = listing["actor"]
            episode = records[actor][listing["i"]]
            trace = episode[1]
            assert row["frame"] == trace["frames"][0]["fingerprint"]
            assert row["hand"] == digest(trace["controls"][9]["proprio"])
            previous = check_timing(row, listing["order"], previous)
            if sensors:
                rebuild(sensors, listing, episode, row)
            groups[actor].append(row)
            groups["all"].append(row)
        assert not f.read(1)
    return dict(
        registered=digest(reg), groups={k: aggregate(v) for k, v in groups.items()}
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--source", type=Path, default=SOURCE)
    ap.add_argument("--sensors", type=Path)
    ap.add_argument("--pack-root", type=Path)
    a = ap.parse_args()
    if a.pack_root:
        a.report.mkdir(parents=True, exist_ok=True)
        pack(a.report, a.pack_root)
    out = verify(a.report, a.source, a.sensors)
    if a.pack_root:
        store(a.report / "summary.json", out)
    assert out == read(a.report / "summary.json")
    for k, r in out["groups"]["all"].items():
        print(k, r)
