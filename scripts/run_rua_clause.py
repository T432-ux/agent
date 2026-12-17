"""Probe temporal scope with matched sentences before replaying physical trials."""

import argparse
from collections import defaultdict
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import sys

S = Path(__file__).resolve().parent
sys.path[:0] = [str(S / k) for k in ("rua_stream", "rua_transfer", "../src")]
from rua_clause.local import reader  # noqa: E402
from rua_clause.queries import schedule, body  # noqa: E402
from rua_relative.protocol import digest, read, HERE, check  # noqa: E402
from rua_relative.episode import verify_reply  # noqa: E402
from rua_relative.pairs import identifier  # noqa: E402
from rua_runs import store, begin, restarts  # noqa: E402
from rua_revision import checkpoint  # noqa: E402
from rua_transfer.serve_models import endpoint  # noqa: E402
from rua_stream.decide import complete  # noqa: E402

REPORT = HERE / "compass/clause"


def configuration():
    check(read(HERE / "protocol.json"))
    original = read(HERE / "compass/protocol.json")
    for file, expected in original["design"]["files"].items():
        if sha256((S / file).read_bytes()).hexdigest() != expected:
            raise ValueError("Changed direction benchmark")
    jobs = schedule()
    variants = dict(
        cpu4=dict(alias=reader.ALIAS, config=reader.version("4b")),
        gpu27=dict(alias=endpoint("27b")[0], config=checkpoint.spec("27b")),
    )
    return dict(
        origin=digest(original),
        jobs=digest([(s.dump(), m) for s, m in jobs]),
        files={
            fn: sha256((S / fn).read_bytes()).hexdigest()
            for fn in (
                "run_rua_clause.py",
                "rua_clause/local.py",
                "rua_clause/queries.py",
            )
        },
        deployments=variants,
    )


def prepare(path, model):
    p = read(path / "protocol.json")
    if digest(p["design"]) != digest(configuration()):
        raise ValueError("Modified protocol")
    alias = p["design"]["deployments"][model]["alias"]
    requests = [body(alias, x.sentence, m) for x, m in schedule()]
    keys = [identifier(b) for b in requests]
    if len(keys) != len(set(keys)):
        raise ValueError("Repeated request")
    return dict(protocol=digest(p), model=model, cases=keys), requests


def measures(rows, manifest):
    scores = defaultdict(lambda: dict(n=0, correct=0, stop=0))
    for (s, m), row, k in zip(schedule(), rows, manifest["cases"], strict=True):
        text = verify_reply(row, k)["text"]
        if row["output_tokens"] > 10:
            raise ValueError("Length violation")
        group = scores[f"{s.style}-{m}"]
        group["n"] += 1
        group["correct"] += int(text == s.target)
        group["stop"] += int(text == "STOP")
    return dict(scores)


def verify(report, model):
    manifest, _ = prepare(report, model)
    results = read(report / (model + ".json"))
    if (
        results["manifest"] != manifest
        or measures(results["rows"], manifest) != results["scores"]
    ):
        raise ValueError("Changed transcript or calculation")
    return results


def record(report, model, server, raw, resume):
    manifest, requests = prepare(report, model)
    if model == "cpu4":

        def verify_server():
            reader.verify("4b", server)

        ask = reader.ask
    else:

        def verify_server():
            checkpoint.verify("27b", server / "server.json")

        def ask(query):
            return complete(query, "27b", timeout=60)

    verify_server()
    start = begin(raw, manifest, resume)
    for i, k in enumerate(manifest["cases"]):
        if i < start:
            continue
        folder = raw / f"{i:03d}"
        folder.mkdir()
        reply = verify_reply(ask(requests[i]), k)
        store(folder / "record.json", reply)
        print(i, reply["text"], flush=True)
    verify_server()
    rows = [read(raw / f"{i:03d}/record.json") for i in range(len(requests))]
    store(raw / "finished.json", [digest(x) for x in rows])
    store(
        report / (model + ".json"),
        dict(
            manifest=manifest,
            rows=rows,
            scores=measures(rows, manifest),
            restarts=restarts(raw),
        ),
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--sign", action="store_true")
    ap.add_argument("--server", type=Path)
    ap.add_argument("--raw", type=Path)
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--model", choices=["cpu4", "gpu27"])
    a = ap.parse_args()
    if a.sign:
        if a.server:
            ap.error("Register separately")
        a.report.mkdir(parents=True, exist_ok=True)
        store(
            a.report / "protocol.json",
            dict(when=datetime.now(timezone.utc).isoformat(), design=configuration()),
        )
        for model in ("cpu4", "gpu27"):
            manifest, _ = prepare(a.report, model)
            print(model, len(manifest["cases"]), digest(manifest))
        return
    if not a.model:
        ap.error("Model required")
    if a.server:
        if not a.raw:
            ap.error("Missing logs")
        record(a.report, a.model, a.server, a.raw, a.resume)
    results = verify(a.report, a.model)
    for k, v in sorted(results["scores"].items()):
        print(k, v["n"], v["correct"], v["stop"])


if __name__ == "__main__":
    main()
