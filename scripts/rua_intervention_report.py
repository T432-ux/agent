"""Common archive and replay entry point for local simulator interventions."""

import argparse
from hashlib import sha256
import json
import lzma
from pathlib import Path
import re

from rua_dojo.protocol import digest, read


def run_report(description, folder, archive, index, capture, grade, compare, fields):
    ap = argparse.ArgumentParser(description=description)
    ap.add_argument("--report", type=Path, default=folder)
    ap.add_argument("--local", type=Path)
    ap.add_argument("--bench", type=Path)
    ap.add_argument("--replay", action="store_true")
    ap.add_argument("--inspect", nargs="+")
    ap.add_argument("--pack", nargs="+")
    ap.add_argument("--pair", nargs=2, action="append", default=[])
    a = ap.parse_args()
    groups = a.pack or a.inspect
    if groups and (not a.local or not a.bench):
        ap.error("Need simulator root and policy records")
    if (a.replay and not a.local) or (a.pack and a.inspect):
        ap.error("Replay requires local raw images. Choose one operation.")
    output = a.report / archive
    study = a.report / index
    if groups:
        assert len(groups) == len(set(groups))
    if a.pack:
        a.report.mkdir(exist_ok=True, parents=True)
        with lzma.open(output, "xt", preset=4, encoding="utf8") as f:
            for label in groups:
                blob = json.dumps(
                    capture(a.local, a.bench, label),
                    ensure_ascii=False,
                    allow_nan=False,
                    separators=(",", ":"),
                )
                assert "/home/" not in blob
                f.write(blob + "\n")
        with study.open("x") as f:
            json.dump(
                dict(
                    groups=groups,
                    pairs=a.pair,
                    sha256=sha256(output.read_bytes()).hexdigest(),
                ),
                f,
                indent=2,
            )
            f.write("\n")
    results, plans = {}, {}

    def accept(name, data):
        assert name == data[0] and re.fullmatch("[a-z0-9-]+", name)
        v = grade(data, a.local if a.replay else None)
        plans[name] = data[1]["protocol"]
        results[name] = v
        print(
            name,
            {k: v["all"][k] for k in fields},
            flush=True,
        )

    if a.inspect:
        for name in groups:
            accept(name, capture(a.local, a.bench, name))
        print(compare(results, plans, a.pair))
        return
    m = read(study)
    assert sha256(output.read_bytes()).hexdigest() == m["sha256"]
    assert m["groups"] and len(m["groups"]) == len(set(m["groups"]))
    with lzma.open(output, "rt", encoding="utf8") as f:
        for name in m["groups"]:
            accept(name, json.loads(f.readline()))
        assert not f.read(1)
    summary = dict(
        study=digest(m), results=results, pairs=compare(results, plans, m["pairs"])
    )
    path = a.report / "outcomes.json"
    if a.pack:
        with path.open("x") as f:
            json.dump(summary, f, ensure_ascii=False, allow_nan=False, indent=2)
            f.write("\n")
    assert summary == read(path)
    print("Verified intervention and native evidence", summary["pairs"])
