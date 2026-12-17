"""Evaluate motion cues with identical endpoint images and physical slip after pickup."""

import argparse
from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
import importlib.metadata as packages
import json
from pathlib import Path
import sys
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [
    str(ROOT / p)
    for p in ("scripts/rua_stream", "scripts/rua_transfer", "scripts", "src")
]

import rua_runs  # noqa: E402
from fixtures import SEEDS, ARMS, scenarios, preface, Friction  # noqa: E402
from history import Observer  # noqa: E402
from serve_models import PROFILES, verify, spec  # noqa: E402
from trial import (  # noqa: E402
    HZ,
    MAX_AGE_MS,
    MAX_REQUESTS,
    NS,
    START,
    expose,
    write,
    sources as base_sources,
)
from world import World  # noqa: E402

HORIZON = 370


def sources():
    return {
        **base_sources(),
        **rua_runs.source(),
        **{
            str(p.relative_to(ROOT)): sha256(p.read_bytes()).hexdigest()
            for p in (ROOT / "src/gpt_g1").glob("*.py")
        },
        **{
            str(p.relative_to(ROOT)): sha256(p.read_bytes()).hexdigest()
            for p in HERE.glob("*.py")
        },
    }


def manifest(split, arm, profile):
    mode, recover, kinds = ARMS[arm]
    config = dict(
        profile=profile,
        memory="delta",
        syntax="brief",
        paused=False,
        mode=mode,
        recover=recover,
        guard=arm == "checked",
    )
    version = dict(
        config=config,
        sources=sources(),
        server=spec(profile),
        packages={
            p: packages.version(p)
            for p in ("numpy", "mujoco", "opencv-python", "Pillow")
        },
        start=START,
        horizon=HORIZON,
        max_age_ms=MAX_AGE_MS,
        hz=HZ,
        requests=MAX_REQUESTS,
        held_tool=True,
        preface="two_equal_endpoints",
        arm=arm,
    )
    return dict(
        split=split,
        seed=SEEDS[split],
        version=version,
        cases=[asdict(c) for c in scenarios(split) if c.family in kinds],
    )


def digest(value):
    return sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def register(file, split):
    if split == "development":
        raise ValueError(split)
    keys = {}
    for profile in PROFILES:
        for arm in ARMS:
            m = manifest(split, arm, profile)
            keys[profile + "-" + arm] = dict(digest=digest(m), n=len(m["cases"]))
    write(
        file,
        dict(
            when=datetime.now(timezone.utc).isoformat(),
            split=split,
            groups=keys,
            protocol="Every layout once, no selection. Disjoint and stratified paired comparisons. Require motion, lift, confirmed release, six stable final poses, no wrong motion or false success. Plain, single slip, repeated slip and motion cues reported separately. Stop after one retry. Keep repeated-slip failures in the denominator.",
        ),
    )


def run(case, config, path):
    ctrl = Observer(
        case.instruction,
        config["profile"],
        mode=config["mode"],
        recover=config["recover"],
        guard=config["guard"],
    )
    rows = []
    end = None
    with World(case.layout) as w:
        fixture = Friction(w, case)
        try:
            expose(w, time.monotonic_ns())
            w.view("wrist")
            start = time.monotonic_ns()
            for tick in range(HORIZON):
                assert tick == w.clock
                target = start + tick * NS
                delay = (target - time.monotonic_ns()) / 1e9
                if delay > 0:
                    time.sleep(delay)
                if tick <= START:
                    preface(case, w)
                actual = w.read()
                before = time.monotonic_ns()
                shot = expose(w, before)
                seen = time.monotonic_ns()
                command, phase = ctrl.tick_once(
                    shot, actual, lambda: w.view("wrist"), start=tick == START
                )
                issued = time.monotonic_ns()
                row = dict(
                    tick=tick,
                    target=target,
                    captured=before,
                    observed=seen,
                    issued=issued,
                    phase=phase,
                    epoch=ctrl.epoch,
                    action_epoch=ctrl.action_epoch,
                    command=command.tolist(),
                    actual=actual.tolist(),
                    poses=w.truth().tolist(),
                    frame=shot.fingerprint,
                    blocked=0,
                )
                fixture.before_step(tick, phase)
                w.step(command)
                row["done"] = time.monotonic_ns()
                rows.append(row)
                if ctrl.terminal:
                    if end is None:
                        end = tick
                    if tick >= max(end + 7, (fixture.restore or 0)):
                        break
        finally:
            ctrl.close()
            record = dict(
                ticks=rows,
                change=None,
                events=ctrl.events,
                requests=ctrl.requests,
                submitted=ctrl.submitted,
                status=ctrl.terminal or "timeout",
                first_dispatch=ctrl.first_dispatch,
                blocked=0,
                fixture=fixture.log,
            )
            write(path / "record.json", record)
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=SEEDS, required=True)
    parser.add_argument("--model", choices=PROFILES)
    parser.add_argument("--arm", choices=ARMS)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--register", action="store_true")
    parser.add_argument("--server", type=Path)
    parser.add_argument("--freeze-from", type=Path)
    parser.add_argument("--lock", type=Path)
    args = parser.parse_args()
    if args.register:
        register(args.out, args.split)
        return
    if not (args.model and args.arm and args.server):
        parser.error("Specify --model, --arm and --server")
    m = manifest(args.split, args.arm, args.model)
    if args.split != "development":
        if not args.freeze_from or not args.lock:
            parser.error("Specify a frozen development run and registration")
        old = json.loads((args.freeze_from / "manifest.json").read_bytes())
        if old["version"] != m["version"] or old["split"] != "development":
            raise ValueError("Development version changed")
        if not all(
            (args.freeze_from / f"{i:03}" / "record.json").exists()
            for i in range(len(old["cases"]))
        ):
            raise ValueError("Incomplete development run")
        entry = json.loads(args.lock.read_bytes())["groups"][
            args.model + "-" + args.arm
        ]
        if entry["digest"] != digest(m):
            raise ValueError("Registration changed")
    if verify(args.model, args.server) != m["version"]["server"]:
        raise ValueError("Unexpected service")
    start = rua_runs.begin(args.out, m, args.resume)
    selected = [c for c in scenarios(args.split) if c.family in ARMS[args.arm][2]]
    for i, c in enumerate(selected):
        if i < start:
            continue
        if sources() != m["version"]["sources"]:
            raise RuntimeError("Source drift")
        folder = args.out / f"{i:03}"
        folder.mkdir()
        r = run(c, m["version"]["config"], folder)
        print(
            i,
            c.name,
            r["status"],
            len(r["ticks"]),
            r["fixture"],
            [
                (q["pair"], round((q["ready"] - q["started"]) / 1e6))
                for q in r["requests"]
            ],
            flush=True,
        )
    if sources() != m["version"]["sources"]:
        raise RuntimeError("Source drift")


if __name__ == "__main__":
    main()
