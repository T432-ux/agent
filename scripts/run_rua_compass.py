"""An instruction that can be completed only with future camera evidence."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
from itertools import groupby
import json
import lzma
from pathlib import Path
import sys

import cv2

FOLDER = Path(__file__).resolve().parent
sys.path[:0] = [str(FOLDER / k) for k in ("rua_stream", "rua_transfer", "../src")]

from rua_runs import begin, line, store, restarts  # noqa: E402
from rua_relative.protocol import HERE, digest, read, check  # noqa: E402
from rua_compass.local import reader  # noqa: E402
from rua_compass.cases import generate, PARTS  # noqa: E402
from rua_compass.groups import collect, summarize, run_again, modes  # noqa: E402
from rua_revision import checkpoint  # noqa: E402
from rua_transfer.serve_models import endpoint  # noqa: E402
from rua_stream.decide import complete  # noqa: E402

REPORT = HERE / "compass"


def unit(part):
    return [list(group) for _, group in groupby(generate(part), lambda x: x.group)]


def design():
    base = read(HERE / "protocol.json")
    check(base)
    paths = sorted((FOLDER / "rua_compass").glob("*.py")) + [
        FOLDER / "rua_amend/tool.py",
        Path(__file__).resolve(),
    ]
    return dict(
        source=digest(base),
        files={
            str(k.relative_to(FOLDER)): sha256(k.read_bytes()).hexdigest()
            for k in paths
        },
        settings={
            p: dict(
                seed=PARTS[p][0],
                layouts=len(unit(p)),
                sha256=digest([c.dump() for c in generate(p)]),
            )
            for p in PARTS
        },
        modes={"fixed": modes(False), "paced": modes(True)},
        variants={
            k: dict(alias=alias, config=config)
            for k, alias, config in (
                ("cpu4", reader.ALIAS, reader.version("4b")),
                ("gpu4", endpoint("4b")[0], checkpoint.spec("4b")),
                ("gpu27", endpoint("27b")[0], checkpoint.spec("27b")),
            )
        },
    )


def providers(model):
    if model == "cpu4":
        return lambda p: reader.verify("4b", p), reader.ask
    name = dict(gpu4="4b", gpu27="27b")[model]
    return lambda p: checkpoint.verify(name, p / "server.json"), lambda body: complete(
        body, name, timeout=60
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, default=REPORT)
    parser.add_argument("--model", choices=["cpu4", "gpu4", "gpu27"])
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
    if a.sign:
        if a.server:
            parser.error("Register separately")
        a.report.mkdir(parents=True, exist_ok=True)
        store(path, dict(when=datetime.now(timezone.utc).isoformat(), design=plan))
        print(read(path)["when"], digest(plan))
        return
    protocol = read(path)
    if digest(protocol["design"]) != digest(plan) or not a.split or not a.model:
        raise ValueError("Check frozen files, split and model")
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
            results = collect(group, alias, ask, paced)
            store(folder / "record.json", results)
            for case, row in zip(group, results, strict=True):
                print(
                    i,
                    case.condition,
                    *(int(row[m]["score"]["success"]) for m in modes(paced)),
                    row["overlap"]["public"]["reason"],
                    flush=True,
                )
        verify(a.server)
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
        table = summarize(groups, rows, alias, paced)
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
    table = summarize(groups, rows, alias, paced)
    if result["numbers"] != table:
        raise ValueError("Score mismatch")
    if a.replay:
        for group, entries in zip(groups, rows, strict=True):
            for case, branches in zip(group, entries, strict=True):
                for row in branches.values():
                    run_again(case, row)
            print("replayed", group[0].group, flush=True)
    for item in ("slide", "quiet", "stop"):
        for mode, data in table[item].items():
            print(
                label,
                item,
                mode,
                data["n"],
                data["success"],
                data["wrong"],
                data["false"],
                data["wait"].get("median"),
            )
    print(table["pairs"], table["difference"])


if __name__ == "__main__":
    main()
