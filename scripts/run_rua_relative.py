"""Register, execute, or replay a local camera-only relative-placement comparison."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
import lzma
from pathlib import Path
import sys

import cv2

SCRIPTS = Path(__file__).resolve().parent
sys.path[:0] = [str(SCRIPTS / p) for p in ("rua_stream", "rua_transfer", "../src")]
from rua_relative.protocol import (  # noqa: E402
    HERE,
    MODES,
    design,
    check,
    read,
    digest,
    manifest,
)
from rua_relative.cases import generate, BATCHES  # noqa: E402
from rua_relative.pairs import paired, replay, summarize  # noqa: E402
from rua_relative.local import reader  # noqa: E402
from rua_runs import store, begin, line, restarts  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=HERE)
    ap.add_argument("--sign", action="store_true")
    ap.add_argument("--split", choices=BATCHES)
    ap.add_argument("--model", choices=["4b", "27b"])
    ap.add_argument("--server", type=Path)
    ap.add_argument("--raw", type=Path)
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--pack", action="store_true")
    ap.add_argument("--replay", action="store_true")
    args = ap.parse_args()
    cv2.setNumThreads(1)
    reg = args.report / "protocol.json"
    if args.sign:
        if args.server or args.pack or args.replay:
            ap.error("Register before execution")
        args.report.mkdir(exist_ok=True, parents=True)
        plan = dict(when=datetime.now(timezone.utc).isoformat(), design=design())
        store(reg, plan)
        print(plan["when"], digest(plan))
        return
    if not args.model or not args.split:
        ap.error("Specify a model and a split")
    plan = read(reg)
    check(plan)
    expected = manifest(plan, args.model, args.split)
    cases = generate(args.split)
    label = f"{args.split}-{args.model}"
    summary = args.report / f"{label}.json"
    archive = args.report / f"{label}.jsonl.xz"
    raw = args.raw
    if args.server:
        if not raw:
            ap.error("Need per-pair run directory")
        reader.verify(args.model, args.server)
        start = begin(raw, expected, args.resume)
        for case in cases[start:]:
            folder = raw / f"{case.index:03d}"
            folder.mkdir()
            pair = paired(case, plan["design"], reader.ALIAS, ask=reader.ask)
            store(folder / "record.json", pair)
            print(
                case.index,
                case.kind,
                *(int(pair[m]["score"]["passed"]) for m in MODES),
                pair["live"]["score"]["emitted"],
                pair["live"]["public"]["reason"],
                flush=True,
            )
        reader.verify(args.model, args.server)
        store(
            raw / "complete.json",
            dict(
                records=[
                    digest(read(raw / f"{c.index:03d}" / "record.json")) for c in cases
                ]
            ),
        )
    if args.pack:
        if not raw or digest(read(raw / "manifest.json")) != digest(expected):
            raise ValueError("Wrong input batch")
        pairs = [read(raw / f"{c.index:03d}" / "record.json") for c in cases]
        if read(raw / "complete.json")["records"] != [digest(p) for p in pairs]:
            raise ValueError("Different raw records")
        totals = summarize(cases, pairs)
        with lzma.open(archive, "xb", preset=3) as f:
            for pair in pairs:
                f.write(line(pair))
        store(
            summary,
            dict(
                manifest=digest(expected),
                restarts=restarts(raw),
                sha256=sha256(archive.read_bytes()).hexdigest(),
                scores=totals,
            ),
        )
    if args.server and not args.pack:
        return
    metrics = read(summary)
    if (
        metrics["manifest"] != digest(expected)
        or metrics["sha256"] != sha256(archive.read_bytes()).hexdigest()
    ):
        raise ValueError("Wrong archive")
    with lzma.open(archive, "rb") as f:
        pairs = [json.loads(row) for row in f]
    totals = summarize(cases, pairs)
    if metrics["scores"] != totals:
        raise ValueError("Score mismatch")
    if args.replay:
        for case, pair in zip(cases, pairs, strict=True):
            replay(case, pair, plan["design"], reader.ALIAS)
            if case.index % 5 == 0:
                print("replayed", case.index, flush=True)
    for key, s in totals.items():
        if key == "audit":
            print(key, s)
        else:
            print(
                label,
                key,
                s["n"],
                *(s[m]["passed"] for m in MODES),
                "plan",
                s["live"]["plan"],
                "false",
                s["live"]["false"],
                "wrong",
                s["live"]["wrong"],
            )


if __name__ == "__main__":
    main()
