"""Can a speech event cancel the setpoint currently being computed?"""

from datetime import datetime, timezone
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
import argparse
import json
import lzma
import random

import cv2
import numpy as np

import run_rua_echo as source
from rua_latch.commit import ARMS
from rua_latch.episode import run, score
from rua_echo.sound import clips
from rua_compass.groups import measure
from rua_relative.protocol import read, digest
from rua_runs import store, line, begin, restarts

HERE = source.REPORT / "latch"
S = source.FOLDER
PHASES = (0, 12, 25, 37, 50, 62, 75, 87)
SPLITS = ("pilot", "held")


def schedule(split):
    entries = []
    groups = ["pilot"] if split == "pilot" else ["new", "transfer"]
    offsets = (12, 62) if split == "pilot" else PHASES
    for part in groups:
        for i in range(len(source.unit(part))):
            entries.extend(
                dict(part=part, index=i, offset=x, quiet=False) for x in offsets
            )
            entries.append(dict(part=part, index=i, offset=0, quiet=True))
    random.Random(179401).shuffle(entries)
    for j, item in enumerate(entries):
        item["order"] = list(ARMS[:: (-1) ** j])
    return entries


def archive(part):
    return source.REPORT / (part + "-cpu4-fixed.jsonl.xz")


@lru_cache(maxsize=3)
def parents(part):
    out = []
    with lzma.open(archive(part)) as data:
        for items, group in zip(source.unit(part), data, strict=True):
            pairs = [
                (s, row["track"])
                for s, row in zip(items, json.loads(group), strict=True)
                if s.variant == "pause"
            ]
            if len(pairs) != 1:
                raise ValueError("Missing control case")
            out.append(pairs[0])
    return out


def design():
    base = read(source.REPORT / "protocol.json")
    if digest(source.design()) != digest(base["design"]):
        raise ValueError("Changed original robot, environment or acoustic model")
    inputs = {}
    for part in ("pilot", "new", "transfer"):
        f = archive(part)
        fp = sha256(f.read_bytes()).hexdigest()
        if read(source.REPORT / (part + "-cpu4-fixed.json"))["sha256"] != fp:
            raise ValueError("Different trajectory")
        inputs[part] = fp
    files = ["run_rua_latch.py", "rua_latch/episode.py", "rua_latch/commit.py"]
    return dict(
        base=digest(base),
        inputs=inputs,
        plan=sha256((HERE / "PLAN.md").read_bytes()).hexdigest(),
        files={f: sha256((S / f).read_bytes()).hexdigest() for f in files},
        groups={k: schedule(k) for k in SPLITS},
        preset=base["design"]["speech"]["preset"],
    )


def case(desc, render):
    item, prior = parents(desc["part"])[desc["index"]]
    samples = clips(item, render)
    if desc["quiet"]:
        samples["input"] = np.zeros_like(samples["input"])
    return item, prior, samples


def test(desc, render, decoder):
    item, prior, samples = case(desc, render)
    results = {}
    for mode in desc["order"]:
        r = run(item, prior, mode, desc["offset"], samples, decoder)
        results[mode] = dict(run=r, score=score(item, r, samples))
    return dict(condition=desc, parent=digest(prior), results=results)


def validate(row, desc, render, decoder):
    item, prior, samples = case(desc, render)
    if (
        desc != row["condition"]
        or row["parent"] != digest(prior)
        or list(row["results"]) != desc["order"]
    ):
        raise ValueError("Not the registered pair")
    common = set()
    for mode, value in row["results"].items():
        orig = value["run"]
        if (
            orig["mode"] != mode
            or orig["offset"] != desc["offset"]
            or score(item, orig, samples, decoder) != value["score"]
        ):
            raise ValueError("Different score or condition")
        common.add(digest([orig["prefix"], orig["audio"]["clips"], orig["start"]]))
        if decoder is not None:
            again = run(item, prior, mode, desc["offset"], samples, replay=orig)
            if digest(again) != digest(orig):
                raise ValueError("Different physical replay")
    if len(common) != 1:
        raise ValueError("Different pickup or audio")


def brief(rows):
    results = {}
    for quiet, name in ((True, "silence"), (False, "voice")):
        data = [item["results"] for item in rows if item["condition"]["quiet"] == quiet]
        group = {}
        for m in ARMS:
            values = [r[m]["score"] for r in data]
            counts = {
                k: sum(v.get(k, 0) for v in values)
                for k in (
                    "detected",
                    "intervened",
                    "held",
                    "old",
                    "retained",
                    "slow",
                    "cycles",
                    "pending_change",
                )
            }
            counts.update(
                n=len(values), escaped=sum(bool(v.get("old")) for v in values)
            )
            for k in ("onset_ms", "hold_ms", "first_send_ms", "hand_mm", "object_mm"):
                counts[k] = measure(v.get(k) for v in values)
            group[m] = counts
        kept = [
            (r["poll"]["score"], r["commit"]["score"])
            for r in data
            if all(r[m]["score"]["detected"] for m in ARMS)
        ]
        group["both"] = len(kept)
        group["faster"] = sum(a["hold_ms"] > b["hold_ms"] for a, b in kept)
        group["saved_ms"] = measure(a["hold_ms"] - b["hold_ms"] for a, b in kept)
        group["saved_object_mm"] = measure(
            a["object_mm"] - b["object_mm"] for a, b in kept
        )
        group["recovered"] = sum(bool(a["old"] and not b["old"]) for a, b in kept)
        group["lost"] = sum(bool(b["old"] and not a["old"]) for a, b in kept)
        results[name] = group
    return results


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=HERE)
    ap.add_argument("--models", type=Path, default=S.parent / ".runtime/speech")
    ap.add_argument("--sign", action="store_true")
    ap.add_argument("--raw", type=Path)
    ap.add_argument("--split", choices=SPLITS)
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
    if (a.raw and a.replay) or (a.resume and not a.raw) or not a.split:
        ap.error("Choose an observation or a replay")
    frozen = read(file)
    if digest(current) != digest(frozen["design"]):
        raise ValueError("Unregistered change")
    render = source.renderer(a.models)
    decoder = (
        source.recognizer(a.models, current["preset"]) if a.raw or a.replay else None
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
            data = test(desc, render, decoder)
            store(folder / "record.json", data)
            validate(data, desc, render, None)
            print(
                i,
                desc["part"],
                desc["index"],
                desc["offset"],
                "quiet" if desc["quiet"] else "voice",
                *(
                    (q.get("old"), q.get("hold_ms"))
                    for q in [data["results"][m]["score"] for m in ARMS]
                ),
                flush=True,
            )
        if digest(current) != digest(design()):
            raise ValueError("Experiment changed during this run")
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
    report = read(results)
    if (
        report["manifest"] != digest(meta)
        or sha256(path.read_bytes()).hexdigest() != report["sha256"]
    ):
        raise ValueError("Changed report")
    with lzma.open(path) as f:
        records = [json.loads(s) for s in f]
    for i, (desc, row) in enumerate(zip(batch, records, strict=True)):
        validate(row, desc, render, decoder if a.replay else None)
        if a.replay and i % 5 == 4:
            print("replayed", i + 1, flush=True)
    if report["summary"] != brief(records):
        raise ValueError("Different counts")
    for k, group in report["summary"].items():
        print(
            a.split,
            k,
            group["both"],
            group["recovered"],
            [
                (
                    m,
                    group[m]["escaped"],
                    group[m]["held"],
                    group[m]["retained"],
                    group[m]["hold_ms"],
                )
                for m in ARMS
            ],
        )


if __name__ == "__main__":
    main()
