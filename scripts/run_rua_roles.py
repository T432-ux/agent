"""Rerun an independently chosen object and destination in simulated LIBERO."""

import argparse
from datetime import datetime, timezone
from itertools import permutations
import json
import lzma
import os
from pathlib import Path
import random
from tempfile import TemporaryDirectory

import run_rua_band as band
from rua_band.controller_impl import signature, valid
from rua_roles.bindings import ARMS
from rua_roles.control import operate
from rua_roles.score import evaluate, summarize
from rua_runs import line, store, restarts, begin
from verify_rua_transfer import read, digest, fingerprint
from verify_rua_unified import canonical

HERE = band.HERE.parent / "roles"
S = band.S
SPLITS = ("pilot", "held")


def schedule(split):
    if split not in SPLITS:
        raise ValueError("Unknown collection")
    indices = [4, 16, 17, 84, 86] if split == "pilot" else list(range(90))
    state = 0 if split == "pilot" else 43
    random.Random(729174).shuffle(indices)
    orders = list(permutations(ARMS))
    return [
        dict(index=i, state=state, order=list(orders[j % 6]))
        for j, i in enumerate(indices)
    ]


def design():
    previous = read(band.HERE / "protocol.json")
    if digest(previous["design"]) != digest(band.design()):
        raise ValueError("Different tools or renderer")
    scripts = [
        S / "run_rua_roles.py",
        S / "rua_cue/panel.py",
        *sorted((S / "rua_roles").glob("*.py")),
    ]
    return dict(
        previous=digest(previous),
        plan=fingerprint(HERE / "PLAN.md"),
        code={p.relative_to(S).as_posix(): fingerprint(p) for p in scripts},
        parts={p: schedule(p) for p in SPLITS},
    )


def reset(case):
    return band.grid.task_input("libero_90", case["index"], case["state"])[0]


def execute(model, arm, identity, ask):
    with TemporaryDirectory() as tmp, band.grid.trial(Path(tmp), identity) as e:
        public = operate(
            arm,
            identity["language"],
            band.PROFILES[model],
            band.spec(model)["alias"],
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
    metrics = dict(task=case["index"])
    for arm, r in row.items():
        if arm != r["arm"]:
            raise ValueError("Wrong comparison")
        p = r["public"]
        for q in p["requests"]:
            key = q["key"]
            response = valid(q["reply"], key)
            if calls.setdefault(key, response) != response:
                raise ValueError("Inconsistent matched answer")
        t = p["policy"]["turns"][0]
        check = t.get("roles")
        initial = check["initial"] if check else t["code"]
        count = 2 if check and check["panel"] is not None else 1
        shared.add(
            digest(
                [
                    p["views"][0],
                    initial,
                    p["requests"][:count],
                    r["controls"][: 10 + count * band.TICKS],
                    r["judge"][: 11 + count * band.TICKS],
                    check
                    and [
                        check[k] for k in ("selected", "panel", "evidence", "revised")
                    ],
                ]
            )
        )
        metrics[arm] = evaluate(r, identity, allowed)
    if len(shared) != 1:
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
    batch = schedule(a.split)
    tasks = [reset(c) for c in batch]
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
        ask = band.live(a.model, a.server)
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
                stats["direct"]["responses"],
                *[
                    (
                        arm,
                        stats[arm]["strict"],
                        stats[arm]["wrong"],
                        stats[arm]["status"],
                    )
                    for arm in ARMS
                ],
                stats["repair"]["changed"],
                flush=True,
            )
        if digest(design()) != digest(frozen):
            raise ValueError("Changed during run")
        band.live(a.model, a.server)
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
