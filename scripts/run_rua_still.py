"""Compare single and continuous evidence for the same post-release claims."""

import argparse
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
import lzma
from pathlib import Path
import sys

import cv2

SRC = Path(__file__).resolve().parent
sys.path[:0] = [str(SRC / p) for p in ("rua_stream", "rua_transfer", "../src")]
from rua_relative.protocol import read, digest, HERE, check, manifest  # noqa: E402
from rua_relative.pairs import summarize  # noqa: E402
from rua_relative.cases import generate  # noqa: E402
from rua_still.continuation import BRANCHES, SEEDS, run, compare  # noqa: E402
from rua_still.witness import WINDOW  # noqa: E402
from rua_runs import begin, store, restarts, line  # noqa: E402


REPORT = HERE / "still"
SPLITS = ("test", "transfer")
MODELS = ("4b", "27b")


def design():
    parent = read(HERE / "protocol.json")
    check(parent)
    resources = (
        "run_rua_still.py",
        "rua_still/witness.py",
        "rua_still/continuation.py",
    )
    return dict(
        parent=digest(parent),
        inputs=[f"{s}-{m}" for s in SPLITS for m in MODELS],
        sample="all existing live claims including mistaken claims after a pause",
        branches=list(BRANCHES),
        seeds=SEEDS,
        window=WINDOW,
        files={k: sha256((SRC / k).read_bytes()).hexdigest() for k in resources},
    )


def contents(split, model):
    base = split + "-" + model
    metrics = read(HERE / (base + ".json"))
    archive = HERE / (base + ".jsonl.xz")
    if (
        metrics["manifest"]
        != digest(manifest(read(HERE / "protocol.json"), model, split))
        or metrics["sha256"] != sha256(archive.read_bytes()).hexdigest()
    ):
        raise ValueError("Unexpected parent")
    with lzma.open(archive) as f:
        rows = [json.loads(x) for x in f]
    cases = generate(split)
    if summarize(cases, rows) != metrics["scores"]:
        raise ValueError("Wrong source scores")
    selected = [
        (c, row["live"])
        for c, row in zip(cases, rows, strict=True)
        if row["live"]["score"]["claimed"]
    ]
    return digest(metrics), selected


def count(items):
    summary = dict(
        n=len(items),
        valid=sum(r["truth"] for _, r in items),
        wrong=sum(r["wrong"] for _, r in items),
    )
    for mode in ("instant", "latest", "series"):
        rows = [(i, r["truth"], r["claimed"][mode]) for i, r in items]
        summary[mode] = dict(
            retained=[i for i, v, s in rows if v and not s],
            false=[i for i, v, s in rows if not v and not s],
            lost=[i for i, v, s in rows if v and s],
            caught=[i for i, v, s in rows if not v and s],
            reasons=dict(Counter(s for _, _, s in rows if s)),
        )
    return summary


def results(selected, trials):
    entries = []
    for (c, old), data in zip(selected, trials, strict=True):
        stats = compare(c, old, data)
        entries.append(dict(index=c.index, kind=c.kind, rows=stats))
    totals = {}
    for name in ("placement", "pause"):
        keep = [e for e in entries if (e["kind"] == "pause") == (name == "pause")]
        totals[name] = {
            k: count([(e["index"], e["rows"][k]) for e in keep]) for k in BRANCHES
        }
    return dict(totals=totals, entries=entries)


def execute(c, old):
    return {k: run(c, old, k) for k in BRANCHES}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--sign", action="store_true")
    ap.add_argument("--model", choices=MODELS)
    ap.add_argument("--split", choices=SPLITS)
    ap.add_argument("--raw", type=Path)
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--replay", action="store_true")
    a = ap.parse_args()
    cv2.setNumThreads(1)
    reg = a.report / "protocol.json"
    if a.sign:
        if a.raw or a.replay or a.model or a.split:
            ap.error("Register separately before seeing the alternate futures")
        a.report.mkdir(parents=True, exist_ok=True)
        spec = dict(when=datetime.now(timezone.utc).isoformat(), design=design())
        store(reg, spec)
        print(spec["when"], digest(spec))
        return
    lock = read(reg)
    if lock["design"] != design():
        raise ValueError("Changed study")
    if not a.model or not a.split or (a.resume and not a.raw):
        ap.error("Specify a registered model and split")
    parent, selected = contents(a.split, a.model)
    spec = dict(
        registration=digest(lock),
        parent=parent,
        cases=[
            dict(index=c.index, source=digest(row), split=c.split)
            for c, row in selected
        ],
    )
    stem = a.split + "-" + a.model
    output = a.report / (stem + ".json")
    archive = a.report / (stem + ".jsonl.xz")
    if a.raw:
        start = begin(a.raw, spec, a.resume)
        for n, (c, old) in enumerate(selected):
            if n < start:
                continue
            d = a.raw / f"{n:03d}"
            d.mkdir()
            data = execute(c, old)
            compare(c, old, data)
            store(d / "record.json", data)
            print(n, c.index, c.kind, flush=True)
        values = [
            read(a.raw / f"{i:03d}" / "record.json") for i in range(len(selected))
        ]
        scores = results(selected, values)
        store(a.raw / "complete.json", dict(records=[digest(v) for v in values]))
        with lzma.open(archive, "xb", preset=3) as f:
            for record in values:
                f.write(line(record))
        store(
            output,
            dict(
                manifest=digest(spec),
                restarts=restarts(a.raw),
                sha256=sha256(archive.read_bytes()).hexdigest(),
                scores=scores,
            ),
        )
    stored = read(output)
    if (
        stored["manifest"] != digest(spec)
        or stored["sha256"] != sha256(archive.read_bytes()).hexdigest()
    ):
        raise ValueError("Mismatched samples")
    with lzma.open(archive) as f:
        values = [json.loads(b) for b in f]
    info = results(selected, values)
    if info != stored["scores"]:
        raise ValueError("Unexpected summaries")
    if a.replay:
        for (c, old), expected in zip(selected, values, strict=True):
            if digest(execute(c, old)) != digest(expected):
                raise ValueError(f"Inconsistent camera or dynamics at {c.index}")
            print("replayed", c.index, flush=True)
    for k, v in info["totals"]["placement"].items():
        print(
            stem,
            k,
            v["n"],
            v["valid"],
            [
                (len(v[m]["retained"]), len(v[m]["false"]))
                for m in ("instant", "latest", "series")
            ],
        )
    print(
        "pause quiet",
        [
            len(info["totals"]["pause"]["quiet"][m]["false"])
            for m in ("instant", "latest", "series")
        ],
    )


if __name__ == "__main__":
    main()
