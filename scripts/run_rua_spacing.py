"""Does reserving room for a second object improve a model-chosen two-step task?"""

import argparse
from datetime import datetime, timezone
from itertools import permutations
import json
import lzma
import os
from pathlib import Path
import random
from tempfile import TemporaryDirectory
from unittest.mock import patch

import run_rua_incline as protocol
from run_rua_incline import band, live, spec
from rua_band.controller_impl import signature, valid
from rua_incline import menu
from rua_spacing import motion
from rua_spacing.motion import MODES as ARMS
from rua_spacing.judge import evaluate, summarize
from rua_runs import line, store, restarts, begin
from verify_rua_transfer import read, digest, fingerprint
from verify_rua_unified import canonical

HERE = protocol.HERE.parent / "spacing"
SPLITS = ("pilot", "paired")
S = protocol.S


def schedule(split):
    if split not in SPLITS:
        raise ValueError("Unknown panel")
    ids = [0] if split == "pilot" else list(range(20, 40))
    random.Random(48375).shuffle(ids)
    orders = list(permutations(ARMS))
    return [
        dict(
            index=index,
            task=["libero_10", 8, index],
            order=list(orders[j % len(orders)]),
        )
        for j, index in enumerate(ids)
    ]


def design():
    base = read(protocol.HERE / "protocol.json")
    if digest(base["design"]) != digest(protocol.design()):
        raise ValueError("Different renderer, models or tools")
    files = [S / "run_rua_spacing.py", *sorted((S / "rua_spacing").glob("*.py"))]
    return dict(
        previous=digest(base),
        plan=fingerprint(HERE / "PLAN.md"),
        code={p.relative_to(S).as_posix(): fingerprint(p) for p in files},
        arms=ARMS,
        panels={k: schedule(k) for k in SPLITS},
    )


def execute(model, arm, identity, ask):
    # The observer and the desktop model see the existing menu throughout.
    def route(_mode, _options, *params):
        return motion.execute(arm, *params)

    with TemporaryDirectory() as tmp, band.grid.trial(Path(tmp), identity) as e:
        with patch.object(menu, "dispatch", route):
            public = menu.play(
                "desk",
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
    exposure = digest(next(iter(row.values()))["public"]["views"][0]["view"])
    initial = []
    for arm, r in row.items():
        if arm != r["arm"]:
            raise ValueError("Wrong comparison")
        p = r["public"]
        for q in p["requests"]:
            key = q["key"]
            response = valid(q["reply"], key)
            if calls.setdefault(key, response) != response:
                raise ValueError("Inconsistent matched answer")
        metrics[arm] = evaluate(r, identity, exposure, allowed)
        if arm != "center":
            turns = p["policy"]["turns"]
            candidates = [t["outcome"] for t in turns if "reservation" in t["outcome"]]
            if candidates:
                first = candidates[0]
                until = (
                    first["segments"][0].get("observation", len(r["controls"]))
                    if first["segments"]
                    else len(r["controls"])
                )
                initial.append(
                    digest(
                        [
                            first["reservation"],
                            r["controls"][:until],
                            r["judge"][: until + 1],
                        ]
                    )
                )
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
    if initial and (len(initial) != 2 or initial[0] != initial[1]):
        raise ValueError(
            "The placement controllers diverged before the first observation"
        )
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
    batch = schedule(a.split)
    tasks = [band.grid.task_input(*q["task"])[0] for q in batch]
    manifest = dict(
        protocol=digest(protocol),
        model=a.model,
        split=a.split,
        inputs=tasks,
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
