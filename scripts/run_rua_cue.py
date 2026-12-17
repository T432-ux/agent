"""Replay pre-motion identification without using outcomes in a query."""

from pathlib import Path
import sys
from datetime import datetime, timezone
import argparse

import cv2

S = Path(__file__).resolve().parent
sys.path[:0] = [
    str(S / k)
    for k in (
        "rua_affordance",
        "rua_rim",
        "rua_compact",
        "rua_stream",
        "rua_transfer",
        "../src",
    )
]

from rua_cue.suite import OLD, SOURCE, SEED, parents, cards, tasks, table  # noqa: E402
from rua_cue.local import reader  # noqa: E402
from rua_runs import store, begin, restarts  # noqa: E402
from rua_revision import checkpoint  # noqa: E402
from rua_stream.decide import complete  # noqa: E402
from rua_transfer.serve_models import endpoint  # noqa: E402
from verify_rua_transfer import read, digest, fingerprint  # noqa: E402

DEFAULT = OLD / "cue"
PROFILES = ("cpu4", "cpu27", "gpu27")


def setup(model):
    if model == "gpu27":
        return dict(alias=endpoint("27b")[0], version=checkpoint.spec("27b"))
    size = "4b" if model == "cpu4" else "27b"
    return dict(alias=reader.ALIAS, version=reader.version(size))


def bind(model):
    if model == "gpu27":
        return lambda p: checkpoint.verify(
            "27b", p / "server.json"
        ), lambda q: complete(q, "27b", timeout=65)
    return lambda p: reader.verify("4b" if model == "cpu4" else "27b", p), reader.ask


def plan(displays):
    paths = [
        "run_rua_cue.py",
        "rua_cue/suite.py",
        "rua_cue/panel.py",
        "rua_cue/local.py",
        "rua_affordance/catalog.py",
        "rua_rim/rings.py",
        "rua_transfer/sensing.py",
        "rua_palette/controls.py",
        "rua_stream/decide.py",
        "rua_focus/reader.py",
        "rua_focus/experiment.py",
    ]
    return dict(
        archive=fingerprint(OLD / "episodes.jsonl.xz"),
        batch=SOURCE,
        seed=SEED,
        profiles={k: setup(k) for k in PROFILES},
        files={k: fingerprint(S / k) for k in paths},
        displays=digest(displays),
    )


def check(body, key):
    if not (
        body["request_sha256"] == key
        and body["sent"] <= body["first"] <= body["end"]
        and body["input_tokens"] > 0
        and 0 < body["output_tokens"] <= 4
    ):
        raise ValueError("Invalid model response")
    return body


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=DEFAULT)
    ap.add_argument("--sign", action="store_true")
    ap.add_argument("--photos", type=Path)
    ap.add_argument("--model", choices=PROFILES)
    ap.add_argument("--server", type=Path)
    ap.add_argument("--raw", type=Path)
    ap.add_argument("--resume", action="store_true")
    a = ap.parse_args()
    cv2.setNumThreads(1)
    if a.sign:
        if a.server or not a.photos:
            ap.error("Register first with archived sensor images")
        a.report.mkdir(parents=True, exist_ok=True)
    data = parents()
    display = cards(data, a.report, a.photos, write=a.sign)
    design = plan(display)
    path = a.report / "protocol.json"
    if a.sign:
        store(path, dict(when=datetime.now(timezone.utc).isoformat(), design=design))
        print(digest(design), len(display))
        return
    protocol = read(path)
    if not a.model or protocol["design"] != design:
        raise ValueError("Changed measurements, server, or experiment")
    actor = design["profiles"][a.model]["alias"]
    queries, records = tasks(data, display, a.report, actor)
    manifest = dict(
        protocol=digest(protocol),
        model=a.model,
        cases=list(queries),
        records=digest(records),
    )
    output = a.report / (a.model + ".json")
    if a.server:
        if not a.raw:
            ap.error("Raw observations required")
        verify, ask = bind(a.model)
        verify(a.server)
        start = begin(a.raw, manifest, a.resume)
        for i, (key, body) in enumerate(queries.items()):
            if i < start:
                continue
            target = a.raw / f"{i:03d}"
            target.mkdir()
            reply = check(ask(body), key)
            store(target / "record.json", reply)
            print(i, len(queries), reply["text"], flush=True)
        verify(a.server)
        rows = {
            k: check(read(a.raw / f"{i:03d}/record.json"), k)
            for i, k in enumerate(queries)
        }
        store(a.raw / "finished.json", [digest(r) for r in rows.values()])
        store(output, dict(manifest=manifest, replies=rows, restarts=restarts(a.raw)))
    raw = read(output)
    if raw["manifest"] != manifest or list(raw["replies"]) != list(queries):
        raise ValueError("Different records")
    replies = {k: check(r, k) for k, r in raw["replies"].items()}
    base = read(OLD / "summary.json")["batches"][SOURCE]["rows"]
    results = table(data, display, records, replies, base)
    summary = output.with_name("effects-" + output.name)
    if a.server:
        store(summary, results)
    if results != read(summary):
        raise ValueError("Changed analysis")
    for mode, v in results["estimates"].items():
        print(mode, {k: n for k, n in v.items() if k != "changed"})
    print(results["counts"])


if __name__ == "__main__":
    main()
