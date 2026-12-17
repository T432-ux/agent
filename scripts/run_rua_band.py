"""Independent desk-vs-extra LIBERO decisions on all pre-screened resets."""

from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import argparse
import json
import lzma
import os

import survey_rua_band as survey
import decide
from rua_band.controller_impl import play, ARMS, TICKS
from rua_band.judge import order, compare, check_initial, score
from rua_band.local import reader
from rua_runs import begin, store, line, restarts
from rua_transfer.serve_models import endpoint
from verify_rua_affordance import subjects
from verify_rua_transfer import read, digest, fingerprint
from verify_rua_unified import canonical

grid, S, HERE = survey.grid, survey.S, survey.HERE
PROFILES = {"cpu4": "4b", "cpu27": "27b", "gpu27": "27b"}


def spec(name):
    release = PROFILES[name]
    return (
        dict(alias=endpoint(release)[0], version=grid.checkpoint.spec(release))
        if name == "gpu27"
        else dict(alias=reader.ALIAS, version=reader.version(release))
    )


def live(name, server):
    release = PROFILES[name]
    if name == "gpu27":
        grid.checkpoint.verify(release, server / "server.json")
        return lambda q: decide.complete(q, release, timeout=75)
    reader.verify(release, server)

    def call(q):
        if q["model"] != reader.ALIAS or "private-band" in decide.PROFILES:
            raise ValueError("Wrong actor")
        decide.PROFILES["private-band"] = (reader.ALIAS, reader.PORT)
        try:
            return decide.complete(q, "private-band", timeout=600)
        finally:
            del decide.PROFILES["private-band"]

    return call


def design():
    files = [
        "run_rua_band.py",
        "rua_band/judge.py",
        "rua_band/controller_impl.py",
        "rua_band/motion.py",
        "rua_band/local.py",
        "rua_focus/reader.py",
        "rua_desk/point.py",
        "rua_palette/controls.py",
        "verify_rua_affordance.py",
        "verify_rua_unified.py",
        "verify_rua_transfer.py",
        "rua_runs.py",
    ]
    optics = read(HERE / "sensors.json")
    if digest(survey.design()) != digest(optics["design"]):
        raise ValueError("Unregistered sensors")
    return dict(
        files={f: fingerprint(S / f) for f in files},
        sensors=digest(optics),
        plan=fingerprint(HERE / "PLAN.md"),
        ticks=TICKS,
        arms=ARMS,
        models={k: spec(k) for k in PROFILES},
    )


def execute(model, desc, row, ask):
    reset = row["reset"]
    with TemporaryDirectory() as tmp, grid.trial(Path(tmp), reset) as e:
        public = play(
            desc["arm"],
            reset["language"],
            PROFILES[model],
            spec(model)["alias"],
            e.state,
            e.photo,
            e.advance,
            ask,
        )
        return json.loads(
            line(
                dict(
                    assignment=desc,
                    public=public,
                    controls=e.trace,
                    frames=e.photos,
                    judge=e.privileged,
                )
            )
        )


def physical_replay(model, desc, row, old):
    pending = deque(old["public"]["requests"])

    def answer(_):
        if not pending:
            raise ValueError("Asked an extra question")
        return pending.popleft()["reply"].copy()

    back = execute(model, desc, row, answer)
    if pending or canonical(back) != canonical(old):
        raise ValueError(f"Physical replay mismatch in {desc}")
    return back


def validate(record, desc, row, allowed):
    if record["assignment"] != desc:
        raise ValueError("Assignment mismatch")
    check_initial(row, record)
    return dict(
        assignment=desc, score=score(record, allowed[row["reset"]["bddl_sha256"]])
    )


def collect(a, manifest, batch, allowed):
    start = begin(a.raw, manifest, a.resume)
    ask = live(a.model, a.server)
    for i, desc in enumerate(manifest["cases"]):
        if i < start:
            continue
        folder = a.raw / f"{i:03d}"
        folder.mkdir()
        row = batch["rows"][desc["index"]]
        record = execute(a.model, desc, row, ask)
        store(folder / "record.json", record)
        stats = validate(record, desc, row, allowed)["score"]
        print(
            a.split,
            a.model,
            i,
            desc["index"],
            desc["arm"],
            stats["responses"],
            stats["native"],
            stats["strict"],
            stats["reason"],
            flush=True,
        )
    live(a.model, a.server)
    return [read(a.raw / f"{i:03d}/record.json") for i in range(len(manifest["cases"]))]


def check(a, manifest, batch, records, allowed):
    scores = []
    for d, old in zip(manifest["cases"], records, strict=True):
        row = batch["rows"][d["index"]]
        result = validate(old, d, row, allowed)
        if a.replay:
            new = physical_replay(a.model, d, row, old)
            if validate(new, d, row, allowed) != result:
                raise ValueError("Score disagreement")
        scores.append(result)
    return compare(batch, scores)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, default=HERE)
    parser.add_argument("--sign", action="store_true")
    parser.add_argument("--model", choices=PROFILES)
    parser.add_argument("--split", choices=survey.PARTS)
    parser.add_argument("--raw", type=Path)
    parser.add_argument("--server", type=Path)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--replay", action="store_true")
    a = parser.parse_args()
    grid.cv2.setNumThreads(1)
    protocol = a.report / "protocol.json"
    if a.sign:
        if a.raw or a.server or a.replay or a.resume:
            parser.error("Register separately")
        a.report.mkdir(parents=True, exist_ok=True)
        store(
            protocol, dict(when=datetime.now(timezone.utc).isoformat(), design=design())
        )
        print(digest(read(protocol)))
        return
    if (
        not a.model
        or not a.split
        or bool(a.server) != bool(a.raw)
        or (a.replay and a.raw)
        or (a.resume and not a.raw)
    ):
        parser.error("Choose one model, split, and mode")
    meta = read(protocol)
    if digest(design()) != digest(meta["design"]):
        raise ValueError("Unregistered controller")
    batch = survey.verify(HERE, a.split)
    manifest = dict(
        protocol=digest(meta),
        obs=digest(batch),
        split=a.split,
        model=a.model,
        cases=list(order(batch)),
    )
    key = f"{a.model}-{a.split}"
    archive = a.report / (key + ".jsonl.xz")
    summary = a.report / (key + ".json")
    allowed = subjects(
        Path(os.environ["LIBERO_SOURCE"]),
        [batch["rows"][i]["reset"] for i in batch["effective"]],
    )
    if a.raw:
        records = collect(a, manifest, batch, allowed)
        if digest(design()) != digest(meta["design"]):
            raise ValueError("Changed during execution")
        with lzma.open(archive, "xb", preset=3) as f:
            f.writelines(map(line, records))
        interruptions = restarts(a.raw)
        store(a.raw / "finished.json", [digest(r) for r in records])
    else:
        with lzma.open(archive, "rb") as f:
            records = [json.loads(s) for s in f]
        interruptions = read(summary)["interruptions"]
    stats = check(a, manifest, batch, records, allowed)
    result = dict(
        manifest=manifest,
        archive=fingerprint(archive),
        records=[digest(r) for r in records],
        interruptions=interruptions,
        **stats,
    )
    if a.raw:
        store(summary, result)
    if result != read(summary):
        raise ValueError("Archived summary mismatch")
    print(key, stats["screened"], stats["paired"], stats["counts"], flush=True)


if __name__ == "__main__":
    main()
