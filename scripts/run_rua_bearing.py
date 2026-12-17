"""Paired spoken motion corrections on the table plane, with separate angle scoring."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
import lzma
from pathlib import Path

import cv2
import run_rua_echo as source
import decide
from rua_bearing.scenes import groups as unit, PARTS, MODES
from rua_bearing.local import reader
from rua_bearing.groups import table as totals, validate, collect
from rua_echo.sound import metadata, clips
from rua_runs import store, line, begin, restarts
from rua_relative.protocol import read, digest
from rua_revision import checkpoint

FOLDER = source.FOLDER
REPORT = source.REPORT / "bearing"
renderer = source.renderer
recognizer = source.recognizer


def waveforms(part, render):
    return [metadata(clips(c, render)) for group in unit(part) for c in group]


def design():
    old = read(source.REPORT / "protocol.json")
    if digest(source.design()) != digest(old["design"]):
        raise ValueError("Different base controller")
    files = sorted((FOLDER / "rua_bearing").glob("*.py")) + [
        Path(__file__).resolve(),
        FOLDER / "rua_latch/commit.py",
        FOLDER / "rua_focus/reader.py",
    ]
    return dict(
        source=digest(old),
        plan=sha256((REPORT / "PLAN.md").read_bytes()).hexdigest(),
        speech=old["design"]["speech"],
        files={
            str(f.relative_to(FOLDER)): sha256(f.read_bytes()).hexdigest()
            for f in files
        },
        cases={st: digest([[q.dump() for q in g] for g in unit(st)]) for st in PARTS},
        variants=dict(
            cpu4=dict(alias=reader.ALIAS, config=reader.version("4b")),
            cpu27=dict(alias=reader.ALIAS, config=reader.version("27b")),
            gpu27=dict(alias=source.endpoint("27b")[0], config=checkpoint.spec("27b")),
        ),
    )


def providers(model):
    if model == "gpu27":
        return source.providers(model)
    size = "4b" if model == "cpu4" else "27b"

    def invoke(body):
        if body["model"] != reader.ALIAS or "bearing-local" in decide.PROFILES:
            raise ValueError("Different inference endpoint")
        decide.PROFILES["bearing-local"] = (reader.ALIAS, reader.PORT)
        try:
            return decide.complete(body, "bearing-local", timeout=600)
        finally:
            del decide.PROFILES["bearing-local"]

    return lambda path: reader.verify(size, path), invoke


def summarize(groups, rows, alias, paced, render):
    for items, entries in zip(groups, rows, strict=True):
        validate(items, entries, alias, paced, render)
    return totals(groups, rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--models", type=Path, default=FOLDER.parent / ".runtime/speech"
    )
    parser.add_argument("--report", type=Path, default=REPORT)
    parser.add_argument("--model", choices=["cpu4", "cpu27", "gpu27"])
    parser.add_argument("--split", choices=PARTS)
    parser.add_argument("--clock", choices=["fixed", "paced"], default="fixed")
    parser.add_argument("--server", type=Path)
    parser.add_argument("--raw", type=Path)
    parser.add_argument("--sign", action="store_true")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--pack", action="store_true")
    parser.add_argument("--replay", action="store_true")
    a = parser.parse_args()
    cv2.setNumThreads(1)
    path = a.report / "protocol.json"
    plan = design()
    render = renderer(a.models)
    if a.sign:
        if a.server:
            parser.error("Register separately")
        a.report.mkdir(parents=True, exist_ok=True)
        store(
            path,
            dict(
                when=datetime.now(timezone.utc).isoformat(),
                design=plan,
                clips={p: waveforms(p, render) for p in PARTS},
            ),
        )
        print(read(path)["when"], digest(plan))
        return
    protocol = read(path)
    if digest(protocol["design"]) != digest(plan) or not a.split or not a.model:
        raise ValueError("Check frozen files, split and model")
    if protocol["clips"][a.split] != waveforms(a.split, render):
        raise ValueError("Digital input or reply differs from registration")
    decoder = (
        recognizer(a.models, plan["speech"]["preset"]) if a.server or a.replay else None
    )
    groups = unit(a.split)
    label = f"{a.split}-{a.model}-{a.clock}"
    manifest = dict(
        protocol=digest(protocol),
        model=a.model,
        clock=a.clock,
        split=a.split,
        cases=[digest([c.dump() for c in group]) for group in groups],
    )
    alias = plan["variants"][a.model]["alias"]
    paced = a.clock == "paced"
    summary = a.report / (label + ".json")
    archive = a.report / (label + ".jsonl.xz")
    if a.server:
        if not a.raw:
            parser.error("Raw records required")
        verify, ask = providers(a.model)
        verify(a.server)
        start = begin(a.raw, manifest, a.resume)
        for i, group in enumerate(groups):
            if i < start:
                continue
            folder = a.raw / f"{i:03d}"
            folder.mkdir()
            results = collect(group, alias, ask, paced, render, decoder)
            store(folder / "record.json", results)
            for case, row in zip(group, results, strict=True):
                print(
                    i,
                    case.variant,
                    *(int(row[m]["score"]["passed"]) for m in MODES),
                    row["vector"]["public"]["reason"],
                    flush=True,
                )
        verify(a.server)
        if digest(design()) != digest(plan):
            raise ValueError("Changed after registration")
        store(
            a.raw / "finished.json",
            [
                digest(read(a.raw / f"{i:03d}" / "record.json"))
                for i in range(len(groups))
            ],
        )
    if a.pack:
        rows = [read(a.raw / f"{i:03d}" / "record.json") for i in range(len(groups))]
        if digest(read(a.raw / "manifest.json")) != digest(manifest) or read(
            a.raw / "finished.json"
        ) != [digest(r) for r in rows]:
            raise ValueError("Incomplete or modified run")
        table = summarize(groups, rows, alias, paced, render)
        with lzma.open(archive, "xb", preset=3) as f:
            for row in rows:
                f.write(line(row))
        store(
            summary,
            dict(
                manifest=digest(manifest),
                sha256=sha256(archive.read_bytes()).hexdigest(),
                numbers=table,
                restarts=restarts(a.raw),
            ),
        )
    if a.server and not a.pack:
        return
    result = read(summary)
    if (
        result["manifest"] != digest(manifest)
        or sha256(archive.read_bytes()).hexdigest() != result["sha256"]
    ):
        raise ValueError("Wrong group or archive")
    with lzma.open(archive, "rb") as f:
        rows = [json.loads(b) for b in f]
    table = summarize(groups, rows, alias, paced, render)
    if result["numbers"] != table:
        raise ValueError("Score mismatch")
    if a.replay:
        for group, entries in zip(groups, rows, strict=True):
            validate(group, entries, alias, paced, render, decoder)
            print("replayed", group[0].layout_index, flush=True)
    for kind in ("double", "single", "pause"):
        for mode, vals in table["counts"][kind].items():
            print(
                label,
                kind,
                mode,
                *[vals[k] for k in ("n", "passed", "wrong", "false", "late")],
            )
    print(table["paired"], table["changes"])


if __name__ == "__main__":
    main()
