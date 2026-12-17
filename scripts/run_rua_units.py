"""Do explicit spoken units support a held object's new destination?"""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
import lzma
from pathlib import Path

import run_rua_bearing as bearing
import check_rua_units as hearing
from rua_units.scenes import groups, PARTS
from rua_units.experiment import table, verify, collect
from rua_units.listening import decoder
from rua_echo.sound import clips, metadata
from rua_runs import begin, line, restarts, store
from rua_relative.protocol import digest, read

S = bearing.FOLDER
HERE = hearing.HERE


def design():
    old = read(bearing.REPORT / "protocol.json")
    if digest(bearing.design()) != digest(old["design"]):
        raise ValueError("Changed controller or endpoints")
    speech = read(HERE / "speech-protocol.json")
    if digest(hearing.design()) != digest(speech["plan"]):
        raise ValueError("Changed decoder")
    files = [Path(__file__).resolve(), *sorted((S / "rua_units").glob("*.py"))]
    return dict(
        base=digest(old),
        speech=digest(speech),
        files={
            str(p.relative_to(S)): sha256(p.read_bytes()).hexdigest() for p in files
        },
        cases={k: digest([[i.dump() for i in g] for g in groups(k)]) for k in PARTS},
    )


def waveforms(grouped, render):
    return [metadata(clips(item, render)) for group in grouped for item in group]


def models(directory):
    baseline = decoder(directory, "plain")
    enriched = decoder(directory, "metric")
    return dict(plain=baseline, metric=enriched, check=enriched)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--models", type=Path, default=S.parent / ".runtime/speech")
    ap.add_argument("--report", type=Path, default=HERE)
    ap.add_argument("--sign", action="store_true")
    ap.add_argument("--server", type=Path)
    ap.add_argument("--model", choices=["cpu4", "cpu27", "gpu27"])
    ap.add_argument("--split", choices=PARTS)
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--replay", action="store_true")
    ap.add_argument("--raw", type=Path)
    args = ap.parse_args()
    bearing.cv2.setNumThreads(1)
    plan = design()
    render = bearing.renderer(args.models)
    path = args.report / "protocol.json"
    if args.sign:
        if args.server or args.raw or args.resume or args.replay:
            ap.error("Register separately")
        args.report.mkdir(parents=True, exist_ok=True)
        waves = {k: waveforms(groups(k), render) for k in PARTS}
        store(
            path,
            dict(when=datetime.now(timezone.utc).isoformat(), design=plan, clips=waves),
        )
        print(digest(read(path)))
        return
    protocol = read(path)
    if (
        not args.split
        or not args.model
        or bool(args.server) != bool(args.raw)
        or args.replay
        and args.raw
        or args.resume
        and not args.raw
    ):
        ap.error("Choose model, collection and mode")
    batch = groups(args.split)
    if digest(plan) != digest(protocol["design"]) or protocol["clips"][
        args.split
    ] != waveforms(batch, render):
        raise ValueError("Unregistered speech or controller")
    engines = models(args.models) if args.replay or args.server else None
    label = f"{args.split}-{args.model}"
    alias = read(bearing.REPORT / "protocol.json")["design"]["variants"][args.model][
        "alias"
    ]
    meta = dict(
        protocol=digest(protocol),
        model=args.model,
        split=args.split,
        cases=[digest([x.dump() for x in group]) for group in batch],
    )
    archive = args.report / (label + ".jsonl.xz")
    report = args.report / (label + ".json")
    if args.server:
        check, ask = bearing.providers(args.model)
        check(args.server)
        start = begin(args.raw, meta, args.resume)
        for i, group in enumerate(batch):
            if i < start:
                continue
            directory = args.raw / f"{i:03d}"
            directory.mkdir()
            rows = collect(group, alias, ask, render, engines)
            store(directory / "record.json", rows)
            verify(group, rows, alias, render)
            for item, arms in zip(group, rows, strict=True):
                print(
                    i,
                    item.variant,
                    [
                        (m, entry["score"]["reply"], int(entry["score"]["passed"]))
                        for m, entry in arms.items()
                    ],
                    flush=True,
                )
        check(args.server)
        if digest(plan) != digest(design()):
            raise ValueError("Changed after registration")
        hashes = []
        with lzma.open(archive, "xb", preset=3) as f:
            for i in range(len(batch)):
                rows = read(args.raw / f"{i:03d}/record.json")
                hashes.append(digest(rows))
                f.write(line(rows))
        store(args.raw / "finished.json", hashes)
    matrix = []
    with lzma.open(archive) as f:
        for i, (g, data) in enumerate(zip(batch, f, strict=True)):
            rows = json.loads(data)
            verify(g, rows, alias, render, engines if args.replay else None)
            if args.replay:
                print("verified", i, flush=True)
            matrix.append(rows)
    stats = table(batch, matrix)
    result = dict(
        manifest=digest(meta),
        sha256=sha256(archive.read_bytes()).hexdigest(),
        restarts=restarts(args.raw) if args.raw else read(report)["restarts"],
        numbers=stats,
    )
    if args.raw:
        store(report, result)
    if result != read(report):
        raise ValueError("Different results")
    for group in ("double", "single", "pause"):
        for m, r in stats["counts"][group].items():
            print(
                label,
                group,
                m,
                *[r[k] for k in ("n", "passed", "intent", "false", "wrong", "blocked")],
            )


if __name__ == "__main__":
    main()
