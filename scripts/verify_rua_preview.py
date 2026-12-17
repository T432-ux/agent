"""Verify compressed RGB-D sequences and stale-work timing in a preview session."""

import argparse
from collections import Counter
from datetime import datetime
import json
import lzma
from pathlib import Path
import random
import re

from rua_runs import store
import verify_rua_observe as parent
from verify_rua_stream import stats
from verify_rua_transfer import ROOT, digest, fingerprint, read

REPORT = parent.REPORT / "updates"
ARCHIVE = "timing.jsonl.xz"
GAP = 50_000_000
LEAD = 300_000_000
SEED = 184139
STYLES = ("finish", "interrupt")

if not __debug__:
    raise RuntimeError("Assertions required")


def order():
    result = []
    rng = random.Random(SEED)
    for key, n in zip(parent.ACTORS, (14, 67), strict=True):
        for i in range(n):
            modes = list(STYLES)
            rng.shuffle(modes)
            result.append(dict(actor=key, i=i, methods=modes))
    rng.shuffle(result)
    return result


def logcheck(mode, row, count, expected, previous):
    t = row["start"]
    assert t >= previous and type(t) is int
    assert len(row["exposures"]) == count
    previous = t
    for i, (start, end, serial) in enumerate(row["exposures"]):
        assert start >= max(previous, t + i * GAP) and start <= end and serial == i + 1
        previous = end
    assert max(t + 210_000_000, previous) <= row["first"] <= row["stopped"]
    assert t + 240_000_000 <= row["stopped"] <= row["rejected"] <= row["released"]
    assert t + LEAD <= row["released"] <= row["end"]
    active = None
    seen = {}
    last = t
    for serial, event, stamp in row["history"]:
        assert 1 <= serial <= count and last <= stamp <= row["end"]
        assert row["exposures"][serial - 1][0] <= stamp
        assert event in ("start", "skipped", "discarded", "interrupted", "ready")
        if event in ("start", "skipped"):
            assert serial not in seen
            if event == "start":
                assert active is None
                active = serial
        else:
            assert serial == active and seen[serial] == "start"
            active = None
        if event == "interrupted":
            assert mode == "interrupt"
        if event in ("skipped", "discarded", "interrupted"):
            assert serial < count and stamp >= row["exposures"][serial][0]
        seen[serial] = event
        last = stamp
    assert (
        set(seen) == set(range(1, count + 1))
        and active is None
        and seen[count] == "ready"
    )
    age = max(last, row["released"]) - row["exposures"][-1][0]
    if row["status"] == "current":
        assert row["emitted"] == expected and age <= parent.AGE
    else:
        assert row["status"] == "expired" and row["emitted"] is None
        assert row["end"] - row["exposures"][-1][0] > parent.AGE
    return row["end"]


def aggregate(group):
    result = dict(n=len(group), exposures=sum(len(r["frames"]) for r in group))
    waits = {}
    for mode in STYLES:
        records = [q["outputs"][mode] for q in group]
        waits[mode] = [(r["end"] - r["released"]) / 1e6 for r in records]
        outcome = Counter(r["status"] for r in records)
        result[mode] = dict(
            status=dict(outcome),
            wait_ms=stats(waits[mode]),
            last_frame_age_ms=stats(
                [(r["end"] - r["exposures"][-1][0]) / 1e6 for r in records]
            ),
            cancel_call_ms=stats(
                [(r["rejected"] - r["stopped"]) / 1e6 for r in records]
            ),
            compute_events=dict(
                Counter(event for r in records for _, event, _ in r["history"])
            ),
        )
    paired = [
        a - b
        for a, b, item in zip(*waits.values(), group, strict=True)
        if all(x["status"] == "current" for x in item["outputs"].values())
    ]
    result.update(saved_ms=stats(paired), faster=sum(v > 0 for v in paired))
    return result


def pack(report, raw):
    report.mkdir(parents=True)
    store(report / "protocol.json", read(raw / "protocol.json"))
    path = report / ARCHIVE
    assert len(list(raw.glob("[0-9]*.json"))) == len(order())
    with lzma.open(path, "xt", encoding="utf8", preset=4) as out:
        for i in range(len(order())):
            out.write(
                json.dumps(
                    read(raw / f"{i:03}.json"), separators=(",", ":"), allow_nan=False
                )
                + "\n"
            )
    path.with_suffix(".xz.sha256").write_text(f"{fingerprint(path)}  {path.name}\n")


def verify(report, base, actors, sensors=None):
    assert parent.verify(base, actors) == read(base / "summary.json")
    initial = read(base / "protocol.json")
    reg = read(report / "protocol.json")
    assert datetime.fromisoformat(reg["when"]) > datetime.fromisoformat(initial["when"])
    p = reg["plan"]
    assert (
        p["parent"] == digest(initial)
        and p["schedule"] == order()
        and p["seed"] == SEED
    )
    assert (
        p["gap_ns"],
        p["speak_ns"],
        p["cancel_ns"],
        p["command_ns"],
        p["max_age_ns"],
    ) == (GAP, 210_000_000, 240_000_000, LEAD, parent.AGE)
    assert p["sources"] == initial["plan"]["sources"] | {
        str(f.relative_to(ROOT)): fingerprint(f)
        for f in (ROOT / "scripts/rua_preview").glob("*.py")
    }
    if sensors:
        from rua_preview import benchmark as job

        job.fixed.suite.cv2.setNumThreads(1)
        assert job.plan(base) == p
    data = {}
    with lzma.open(actors / parent.base.ARCHIVE, "rt", encoding="utf8") as f:
        for line in f:
            k, _, _, episodes = json.loads(line)
            if k in parent.ACTORS:
                data[k] = episodes
    path = report / ARCHIVE
    assert (
        path.with_suffix(".xz.sha256").read_text()
        == f"{fingerprint(path)}  {path.name}\n"
    )
    rows = []
    previous = 0
    with lzma.open(path, "rt", encoding="utf8") as f:
        for case in p["schedule"]:
            item = json.loads(f.readline())
            public, trace, _ = data[case["actor"]][case["i"]]
            snaps = trace["frames"]
            assert 1 <= len(snaps) <= 4
            assert item["words"] == digest(public["instruction"])
            assert item["frames"] == [s["fingerprint"] for s in snaps]
            assert item["hands"] == [
                digest(trace["controls"][s["step"] - 1]["proprio"]) for s in snaps
            ]
            assert set(item["outputs"]) == set(STYLES)
            for k in ("measurement", "request", "meta"):
                assert re.fullmatch("[a-f0-9]{64}", item["direct"][k])
            for mode in case["methods"]:
                previous = logcheck(
                    mode, item["outputs"][mode], len(snaps), item["direct"], previous
                )
            if sensors:
                frames, words = job.inputs(sensors / case["actor"] / f"{case['i']:03}")
                assert [f.fingerprint for f, _ in frames] == item["frames"] and digest(
                    words
                ) == item["words"]
                assert [digest(q.tolist()) for _, q in frames] == item["hands"]
                frame, q = frames[-1]
                result = job.fixed.expose(frame, q, words, "27b", None)
                assert job.fixed.describe(result) == item["direct"]
            rows.append(item)
        assert not f.read(1)
    return dict(
        registered=digest(reg),
        all=aggregate(rows),
        changes=aggregate([r for r in rows if len(r["frames"]) > 1]),
        single=aggregate([r for r in rows if len(r["frames"]) == 1]),
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--parent", type=Path, default=parent.REPORT)
    ap.add_argument("--actors", type=Path, default=parent.SOURCE)
    ap.add_argument("--sensors", type=Path)
    ap.add_argument("--pack-root", type=Path)
    a = ap.parse_args()
    if a.pack_root:
        pack(a.report, a.pack_root)
    report = verify(a.report, a.parent, a.actors, a.sensors)
    if a.pack_root:
        store(a.report / "summary.json", report)
    assert read(a.report / "summary.json") == report
    for k in ("all", "changes", "single"):
        r = report[k]
        print(k, r["n"], *[r[m]["wait_ms"] for m in STYLES], r["faster"], r["saved_ms"])
