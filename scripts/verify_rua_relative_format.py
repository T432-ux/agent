"""Provenance check of the seven-development-scene formatting comparison."""

import argparse
from pathlib import Path
import sys
from statistics import median

import cv2

SCRIPTS = Path(__file__).resolve().parent
sys.path[:0] = [str(SCRIPTS / p) for p in ("rua_stream", "rua_transfer", "../src")]
from observe import measure  # noqa: E402
from rua_relative.protocol import HERE, read, check, digest  # noqa: E402
from rua_relative.local import reader  # noqa: E402
from rua_relative.cases import generate  # noqa: E402
from rua_relative.rig import Apparatus  # noqa: E402
from rua_relative.episode import verify_reply, consult  # noqa: E402
from rua_relative.form import compact  # noqa: E402
from rua_relative.judge import instructions  # noqa: E402
from rua_runs import store  # noqa: E402

SETS = (
    ("4b", "preflight-4b-b", ("panel", "frame")),
    ("4b", "readable-4b-a", ("form", "names")),
    ("27b", "preflight-27b-b", ("panel", "frame")),
)


def collect(base):
    data = {}
    for model, name, styles in SETS:
        service = read(base / ("service-" + name) / "server.json")
        if service != reader.version(model):
            raise ValueError("Unrecognized CPU model")
        for style in styles:
            data[model + "-" + style] = [
                read(base / name / f"{i}-{style}.json") for i in range(7)
            ]
    return data


def check_rows(rows):
    styles = [model + "-" + style for model, _, modes in SETS for style in modes]
    if set(rows) != set(styles) or any(len(v) != 7 for v in rows.values()):
        raise ValueError("Missing or additional trials")
    data = {k: [] for k in styles}
    for c in generate("pilot"):
        with Apparatus(c.layout) as world:
            frame = measure(0, 0, world.view())
            truth = instructions(
                c, {k: r.xy for k, r in frame.regions.items()}, world.truth()
            )[0]
        for label in styles:
            _, style = label.split("-")
            _, ref = consult(frame, c.text, reader.ALIAS, style, "", "", 0)
            row = rows[label][c.index]
            if (
                row["source"] != frame.fingerprint
                or row["style"] != style
                or row["image"] != ref["image"]
            ):
                raise ValueError("Different measured image")
            reply = verify_reply(row["reply"], ref["request"])
            try:
                answer = compact(reply["text"], style, frame.regions)
            except ValueError:
                answer = ""
            data[label].append(
                dict(
                    expected=truth,
                    chosen=answer,
                    correct=truth == answer,
                    first=truth[:5] == answer[:5],
                    elapsed_ms=round((reply["end"] - reply["sent"]) / 1e6, 3),
                )
            )
    return data


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--report", type=Path, default=HERE)
    cli.add_argument("--write-from", type=Path)
    args = cli.parse_args()
    cv2.setNumThreads(1)
    protocol = read(args.report / "protocol.json")
    check(protocol)
    path = args.report / "format.json"
    if args.write_from:
        rows = collect(args.write_from)
        store(
            path, dict(protocol=digest(protocol), trials=rows, scores=check_rows(rows))
        )
    record = read(path)
    if (
        record["protocol"] != digest(protocol)
        or check_rows(record["trials"]) != record["scores"]
    ):
        raise ValueError("Different initial instruction results")
    for k, v in record["scores"].items():
        print(
            k,
            sum(r["correct"] for r in v),
            sum(r["first"] for r in v),
            median(r["elapsed_ms"] for r in v),
        )


if __name__ == "__main__":
    main()
