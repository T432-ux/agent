"""Measure speech holds with a separately clocked simulated motor."""

from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from itertools import permutations
import argparse
import json
import lzma
import random

import cv2

import run_rua_latch as latch
from rua_tick.servo import MODES
from rua_tick.episode import run
from rua_tick.measurements import score, brief
from rua_relative.protocol import read, digest
from rua_runs import store, line, begin, restarts

HERE = latch.source.REPORT / "tick"
S = latch.S


def schedule(split):
    if split not in latch.SPLITS:
        raise ValueError("Unknown split")
    entries = []
    variants = (
        [(0, 0), (300, 25)]
        if split == "pilot"
        else [(s, o) for s in (0, 120, 300) for o in (0, 25)]
    )
    for name in ("pilot",) if split == "pilot" else ("new", "transfer"):
        for i in range(len(latch.source.unit(name))):
            entries.extend(
                dict(part=name, index=i, stall=s, offset=o, quiet=False)
                for s, o in variants
            )
            entries.append(dict(part=name, index=i, stall=300, offset=0, quiet=True))
    random.Random(530812).shuffle(entries)
    orders = list(permutations(MODES))
    for j, row in enumerate(entries):
        row["order"] = list(orders[j % len(orders)])
    return entries


def design():
    base = read(latch.HERE / "protocol.json")
    if digest(base["design"]) != digest(latch.design()):
        raise ValueError("Different controller or speech model")
    paths = [S / "run_rua_tick.py", *sorted((S / "rua_tick").glob("*.py"))]
    return dict(
        base=digest(base),
        plan=sha256((HERE / "PLAN.md").read_bytes()).hexdigest(),
        sources={
            str(p.relative_to(S)): sha256(p.read_bytes()).hexdigest() for p in paths
        },
        groups={k: schedule(k) for k in latch.SPLITS},
        preset=base["design"]["preset"],
    )


def test(desc, render, decoder):
    item, prior, samples = latch.case(desc, render)
    results = {}
    for mode in desc["order"]:
        r = run(item, prior, desc, mode, samples, decoder)
        results[mode] = dict(run=r, score=score(item, r, desc, samples))
    return dict(condition=desc, parent=digest(prior), results=results)


def validate(row, desc, render, decoder):
    item, prior, samples = latch.case(desc, render)
    if (
        row["condition"] != desc
        or row["parent"] != digest(prior)
        or list(row["results"]) != desc["order"]
    ):
        raise ValueError("Unregistered comparison")
    common = set()
    for m, entry in row["results"].items():
        r = entry["run"]
        if r["mode"] != m or score(item, r, desc, samples, decoder) != entry["score"]:
            raise ValueError("Changed outcome")
        common.add(digest([r["prefix"], r["audio"]["clips"], r["initial"]]))
        if decoder is not None:
            run(item, prior, desc, m, samples, None, replay=r)
    if len(common) != 1:
        raise ValueError("Different pickup or speech")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=HERE)
    ap.add_argument("--models", type=Path, default=S.parent / ".runtime/speech")
    ap.add_argument("--sign", action="store_true")
    ap.add_argument("--raw", type=Path)
    ap.add_argument("--split", choices=latch.SPLITS)
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--replay", action="store_true")
    a = ap.parse_args()
    cv2.setNumThreads(1)
    file = a.report / "protocol.json"
    current = design()
    if a.sign:
        if a.raw or a.replay:
            ap.error("Register separately")
        a.report.mkdir(parents=True, exist_ok=True)
        store(file, dict(when=datetime.now(timezone.utc).isoformat(), design=current))
        print(digest(read(file)))
        return
    if a.raw and a.replay or a.resume and not a.raw or not a.split:
        ap.error("Choose one phase")
    frozen = read(file)
    if digest(current) != digest(frozen["design"]):
        raise ValueError("Unregistered change")
    render = latch.source.renderer(a.models)
    decoder = (
        latch.source.recognizer(a.models, current["preset"])
        if a.raw or a.replay
        else None
    )
    batch = schedule(a.split)
    meta = dict(protocol=digest(frozen), split=a.split, cases=batch)
    path = a.report / (a.split + ".jsonl.xz")
    results = a.report / (a.split + ".json")
    if a.raw:
        start = begin(a.raw, meta, a.resume)
        for i, desc in enumerate(batch):
            if i < start:
                continue
            folder = a.raw / f"{i:03d}"
            folder.mkdir()
            row = test(desc, render, decoder)
            store(folder / "record.json", row)
            validate(row, desc, render, None)
            print(
                i,
                desc["part"],
                desc["index"],
                desc["stall"],
                desc["offset"],
                "quiet" if desc["quiet"] else "voice",
                *[
                    (s.get("hold_ms"), s.get("object_mm"), s.get("retained"))
                    for s in (row["results"][m]["score"] for m in MODES)
                ],
                flush=True,
            )
        if digest(current) != digest(design()):
            raise ValueError("In-flight change")
        records = [read(a.raw / f"{i:03d}/record.json") for i in range(len(batch))]
        store(a.raw / "finished.json", [digest(r) for r in records])
        with lzma.open(path, "xb", preset=3) as f:
            f.writelines(map(line, records))
        store(
            results,
            dict(
                manifest=digest(meta),
                sha256=sha256(path.read_bytes()).hexdigest(),
                summary=brief(records),
                interruptions=restarts(a.raw),
            ),
        )
        del records
    report = read(results)
    if (
        report["manifest"] != digest(meta)
        or sha256(path.read_bytes()).hexdigest() != report["sha256"]
    ):
        raise ValueError("Changed report")
    # Keep only scores while decoding and replaying the large 500 Hz logs.
    compact = []
    with lzma.open(path) as f:
        for i, (desc, raw) in enumerate(zip(batch, f, strict=True)):
            row = json.loads(raw)
            validate(row, desc, render, decoder if a.replay else None)
            compact.append(
                dict(
                    condition=desc,
                    results={m: dict(score=row["results"][m]["score"]) for m in MODES},
                )
            )
            if a.replay and i % 5 == 4:
                print("replayed", i + 1, flush=True)
    if report["summary"] != brief(compact):
        raise ValueError("Different counts")
    for k, group in report["summary"].items():
        print(
            a.split,
            k,
            [
                (
                    m,
                    group[m]["held"],
                    group[m]["retained"],
                    group[m]["old"],
                    group[m]["hold_ms"].get("median"),
                    group[m]["object_mm"].get("median"),
                )
                for m in MODES
            ],
        )


if __name__ == "__main__":
    main()
