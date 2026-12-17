"""Compare two measured supports and the original menu in LIBERO."""

import argparse
from datetime import datetime, timezone
from itertools import permutations
import json
import lzma
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import run_rua_band as band
import survey_rua_incline as survey
import decide
from rua_transfer.serve_models import endpoint
from rua_incline.local import reader
from rua_band.controller_impl import signature, valid
from rua_incline.menu import MODES as ARMS, play as operate
from rua_incline.audit import evaluate, summarize
from rua_runs import line, store, restarts, begin
from verify_rua_transfer import read, digest, fingerprint
from verify_rua_unified import canonical

HERE, S, SPLITS = survey.HERE, band.S, survey.PARTS
PROFILES, grid = band.PROFILES, band.grid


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
        if q["model"] != reader.ALIAS or "private-incline" in decide.PROFILES:
            raise ValueError("Wrong actor")
        decide.PROFILES["private-incline"] = (reader.ALIAS, reader.PORT)
        try:
            return decide.complete(q, "private-incline", timeout=600)
        finally:
            del decide.PROFILES["private-incline"]

    return call


def schedule(batch):
    orders = list(permutations(ARMS))
    return [
        dict(
            index=i,
            exposure=digest(batch["rows"][i]["exposure"]),
            order=list(orders[j % len(orders)]),
        )
        for j, i in enumerate(batch["effective"])
    ]


def design():
    previous = read(band.HERE / "protocol.json")
    optics = read(HERE / "sensors.json")
    if digest(previous["design"]) != digest(band.design()) or digest(
        optics["design"]
    ) != digest(survey.design()):
        raise ValueError("Different tools, initial conditions or renderer")
    scripts = [
        S / "run_rua_incline.py",
        *sorted((S / "rua_incline").glob("*.py")),
    ]
    return dict(
        previous=digest(previous),
        optics=digest(optics),
        plan=fingerprint(HERE / "PLAN.md"),
        code={p.relative_to(S).as_posix(): fingerprint(p) for p in scripts},
        arms=ARMS,
        models={k: spec(k) for k in PROFILES},
        ticks=band.TICKS,
    )


def execute(model, arm, identity, ask):
    with TemporaryDirectory() as tmp, band.grid.trial(Path(tmp), identity) as e:
        public = operate(
            arm,
            identity["language"],
            band.PROFILES[model],
            spec(model)["alias"],
            e.state,
            e.photo,
            e.advance,
            ask,
        )
        return json.loads(
            line(
                dict(
                    arm=arm,
                    public=public,
                    controls=e.trace,
                    frames=e.photos,
                    judge=e.privileged,
                )
            )
        )


def compare(case, identity, model, answer):
    cache = {}

    def ask(request):
        key = signature(request)
        if key not in cache:
            cache[key] = valid(answer(request), key)
        return cache[key].copy()

    return {m: execute(model, m, identity, ask) for m in case["order"]}


def verify(case, identity, model, row, allowed, replay):
    if case["order"] != list(row):
        raise ValueError("Missing or shifted comparison")
    calls = {}
    shared = set()
    metrics = dict(
        index=case["index"], reset=[identity[k] for k in ("suite", "index", "state")]
    )
    original = set()
    for arm, r in row.items():
        if arm != r["arm"]:
            raise ValueError("Wrong comparison")
        p = r["public"]
        for q in p["requests"]:
            key = q["key"]
            response = valid(q["reply"], key)
            if calls.setdefault(key, response) != response:
                raise ValueError("Inconsistent matched answer")
        metrics[arm] = evaluate(r, identity, case["exposure"], allowed)
        shared.add(
            digest(
                [
                    p["views"][0]["view"],
                    r["controls"][: 10 + band.TICKS],
                    r["judge"][: 11 + band.TICKS],
                ]
            )
        )
        if not p["views"][0]["shown"]:
            original.add(digest([p["requests"][0], p["policy"]["turns"][0]["code"]]))
    if len(shared) != 1 or len(original) != 1:
        raise ValueError("Different starting decisions or observations")
    if replay:
        again = compare(
            case, identity, model, lambda request: calls[signature(request)]
        )
        if canonical(again) != canonical(row):
            raise ValueError("Physical or decision replay changed")
    return metrics


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=HERE)
    ap.add_argument("--sign", action="store_true")
    ap.add_argument("--model", choices=band.PROFILES)
    ap.add_argument("--split", choices=SPLITS)
    ap.add_argument("--raw", type=Path)
    ap.add_argument("--server", type=Path)
    ap.add_argument("--replay", action="store_true")
    ap.add_argument("--resume", action="store_true")
    a = ap.parse_args()
    band.grid.cv2.setNumThreads(1)
    design_file = a.report / "protocol.json"
    frozen = design()
    if a.sign:
        if a.raw or a.server or a.resume or a.replay:
            ap.error("Register separately")
        a.report.mkdir(exist_ok=True, parents=True)
        store(
            design_file,
            dict(when=datetime.now(timezone.utc).isoformat(), design=frozen),
        )
        print(digest(read(design_file)))
        return
    if (
        not a.model
        or not a.split
        or bool(a.raw) != bool(a.server)
        or (a.raw and a.replay)
        or (a.resume and not a.raw)
    ):
        ap.error("Select a model, collection and phase")
    protocol = read(design_file)
    if digest(protocol["design"]) != digest(frozen):
        raise ValueError("Protocol has changed")
    observed = survey.verify(HERE, a.split)
    batch = schedule(observed)
    tasks = [observed["rows"][c["index"]]["reset"] for c in batch]
    manifest = dict(
        protocol=digest(protocol),
        model=a.model,
        split=a.split,
        inputs=tasks,
        observations=digest(observed),
        screened=len(observed["rows"]),
        cases=batch,
    )
    name = a.model + "-" + a.split
    file = a.report / (name + ".jsonl.xz")
    results = a.report / (name + ".json")
    allowed = band.subjects(Path(os.environ["LIBERO_SOURCE"]), tasks)
    if a.raw:
        start = begin(a.raw, manifest, a.resume)
        ask = live(a.model, a.server)
        for i, (desc, task) in enumerate(zip(batch, tasks, strict=True)):
            if i < start:
                continue
            folder = a.raw / f"{i:03d}"
            folder.mkdir()
            row = compare(desc, task, a.model, ask)
            store(folder / "record.json", row)
            stats = verify(
                desc, task, a.model, row, allowed[task["bddl_sha256"]], False
            )
            print(
                name,
                i,
                desc["index"],
                *[
                    (
                        arm,
                        stats[arm]["strict"],
                        stats[arm]["wrong"],
                        stats[arm]["responses"],
                        stats[arm]["false_confirmation"],
                        stats[arm]["status"],
                    )
                    for arm in ARMS
                ],
                flush=True,
            )
        if digest(design()) != digest(frozen):
            raise ValueError("Changed during run")
        live(a.model, a.server)
        hashes = []
        with lzma.open(file, "xb", preset=3) as stream:
            for i in range(len(batch)):
                row = read(a.raw / f"{i:03d}/record.json")
                stream.write(line(row))
                hashes.append(digest(row))
        store(a.raw / "finished.json", hashes)
    metrics = []
    with lzma.open(file) as stream:
        for i, (raw, desc, task) in enumerate(zip(stream, batch, tasks, strict=True)):
            row = json.loads(raw)
            metrics.append(
                verify(desc, task, a.model, row, allowed[task["bddl_sha256"]], a.replay)
            )
            if a.replay and i % 5 == 4:
                print("replayed", i + 1, flush=True)
    interruptions = restarts(a.raw) if a.raw else read(results)["interruptions"]
    result = dict(
        manifest=manifest,
        archive=fingerprint(file),
        interruptions=interruptions,
        **summarize(metrics),
    )
    if a.raw:
        store(results, result)
    if result != read(results):
        raise ValueError("Inconsistent outcome")
    for arm, x in result["totals"].items():
        print(name, arm, x)


if __name__ == "__main__":
    main()
