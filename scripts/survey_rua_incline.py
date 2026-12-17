"""Measure sloped planes independently of the robot's language request."""

import argparse
from datetime import datetime, timezone
from pathlib import Path
import random
from tempfile import TemporaryDirectory

import survey_rua_band as band
from rua_incline.scan import inputs, eligible
from rua_runs import begin, store, restarts
from verify_rua_transfer import digest, read, fingerprint

grid = band.grid
S = band.S
HERE = band.HERE.parent / "incline"
PARTS = ("pilot", "paired", "mixed")


def panels(split):
    if split == "pilot":
        cases = [("libero_goal", i, 0) for i in (2, 9)]
    elif split == "paired":
        cases = [("libero_goal", i, j) for j in range(30, 38) for i in (2, 9)]
    elif split == "mixed":
        cases = [
            (name, i, 38)
            for name in (*grid.SUITES, "libero_90")
            for i in range(90 if name == "libero_90" else 10)
        ]
    else:
        raise ValueError("Unknown split")
    random.Random(163997).shuffle(cases)
    return cases


def design():
    old = read(band.HERE / "sensors.json")
    if digest(old["design"]) != digest(band.design()):
        raise ValueError("Changed shared camera or renderer")
    files = ["survey_rua_incline.py", "rua_incline/geometry.py", "rua_incline/scan.py"]
    return dict(
        previous=digest(old),
        plan=fingerprint(HERE / "SCREEN.md"),
        cases={k: panels(k) for k in PARTS},
        files={p: fingerprint(S / p) for p in files},
    )


def verify(root, split):
    frozen = read(root / "sensors.json")
    result = read(root / (split + "-observations.json"))
    rows = result["rows"]
    if (
        digest(frozen["design"]) != digest(design())
        or result["protocol"] != digest(frozen)
        or result["split"] != split
        or result["sha256"] != digest(rows)
    ):
        raise ValueError("Changed input or summary")
    for desc, row in zip(panels(split), rows, strict=True):
        if (
            grid.task_input(*desc)[0] != row["reset"]
            or row["exposure"]["step"] != grid.SETTLE
        ):
            raise ValueError("Different physical reset")
    chosen = [i for i, item in enumerate(rows) if eligible(item["exposure"])]
    if result["eligible"] != chosen or result["effective"] != (
        chosen if split == "mixed" else list(range(len(rows)))
    ):
        raise ValueError("Incomplete screening")
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=HERE)
    ap.add_argument("--sign", action="store_true")
    ap.add_argument("--split", choices=PARTS)
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--raw", type=Path)
    args = ap.parse_args()
    grid.cv2.setNumThreads(1)
    path = args.report / "sensors.json"
    if args.sign:
        if args.raw:
            ap.error("Register separately")
        args.report.mkdir(exist_ok=True, parents=True)
        store(path, dict(when=datetime.now(timezone.utc).isoformat(), design=design()))
        print(digest(read(path)))
        return
    if not args.split:
        ap.error("Select a collection")
    protocol = read(path)
    if digest(protocol["design"]) != digest(design()):
        raise ValueError("Different sensors")
    cases = panels(args.split)
    if args.raw:
        meta = dict(
            protocol=digest(protocol), cases=[list(c) for c in cases], split=args.split
        )
        start = begin(args.raw, meta, args.resume)
        for i, case in enumerate(cases):
            if i < start:
                continue
            out = args.raw / f"{i:03d}"
            out.mkdir()
            reset = grid.task_input(*case)[0]
            with TemporaryDirectory() as temp, grid.trial(Path(temp), reset) as env:
                view, _, _ = inputs(env.photo, env.state)
            store(out / "record.json", dict(reset=reset, exposure=view))
            print(args.split, i, eligible(view), view["reason"], flush=True)
        if digest(protocol["design"]) != digest(design()):
            raise ValueError("Inputs changed")
        rows = [read(args.raw / f"{i:03d}/record.json") for i in range(len(cases))]
        keep = [i for i, row in enumerate(rows) if eligible(row["exposure"])]
        store(args.raw / "finished.json", [digest(r) for r in rows])
        store(
            args.report / (args.split + "-observations.json"),
            dict(
                protocol=digest(protocol),
                split=args.split,
                rows=rows,
                sha256=digest(rows),
                eligible=keep,
                effective=keep if args.split == "mixed" else list(range(len(rows))),
                restarts=restarts(args.raw),
            ),
        )
    summary = verify(args.report, args.split)
    print(args.split, len(summary["rows"]), len(summary["eligible"]))


if __name__ == "__main__":
    main()
