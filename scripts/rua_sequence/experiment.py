"""Move an item and align another to it as typed instructions and physics evolve."""

import argparse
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
    for p in (
        "src",
        "scripts",
        "scripts/rua_stream",
        "scripts/rua_transfer",
        "scripts/rua_console",
    )
]
import cv2  # noqa: E402
from rua_revision import checkpoint  # noqa: E402
import rua_runs  # noqa: E402
from executor import Executor, MODES, MAX_NS  # noqa: E402
from observe import measure  # noqa: E402
from stimulus import Fixture, START, HZ, HORIZON, cases, SEEDS  # noqa: E402
from world import Layout, World  # noqa: E402

NS = 1_000_000_000 // HZ


def play(case, profile, mode, *, factory=Executor, realtime=True):
    actor = factory(profile, mode)
    events = Fixture(case)
    trace = []
    with World(Layout.parse(case["layout"])) as w:
        w.view("wrist")
        measure(w.clock, time.monotonic_ns(), w.view())
        start = time.monotonic_ns()
        stop = None
        try:
            for tick in range(HORIZON):
                due = start + NS * tick
                remaining = due - time.monotonic_ns()
                if realtime and remaining > 0:
                    time.sleep(remaining * 1e-9)
                word = case["instruction"] if tick == START else events.edit(tick)
                arrival = time.monotonic_ns() if word else None
                captured = time.monotonic_ns()
                actual = w.read()
                poses = w.truth()
                view = measure(tick, captured, w.view())
                command, phase = actor.tick(view, actual, lambda: w.view("wrist"), word)
                events.act(w, actor.index, phase)
                issued = time.monotonic_ns()
                w.step(command)
                trace.append(
                    dict(
                        tick=tick,
                        due=due,
                        arrival=arrival,
                        captured=captured,
                        issued=issued,
                        done=time.monotonic_ns(),
                        actual=actual.tolist(),
                        poses=poses.tolist(),
                        shot=view.fingerprint,
                        phase=phase,
                        stage=actor.index,
                        epoch=actor.epoch,
                        command=command.tolist(),
                    )
                )
                if actor.terminal:
                    if stop is None:
                        stop = tick
                    if tick - stop >= 7:
                        break
        finally:
            requests, log = actor.close()
    return dict(
        status=actor.terminal or "timeout",
        ticks=trace,
        requests=requests,
        events=log,
        impulses=events.impulses,
        edit=events.message,
    )


def digest(item):
    return sha256(
        json.dumps(item, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def sources():
    files = list(HERE.glob("*.py")) + list((ROOT / "src/gpt_g1").glob("*.py"))
    files += [
        ROOT / "scripts/rua_stream" / (p + ".py")
        for p in ("world", "control", "observe", "decide", "runtime")
    ]
    files += [
        ROOT / "scripts" / p
        for p in (
            "rua_console/interlock.py",
            "rua_revision/checkpoint.py",
            "rua_transfer/serve_models.py",
            "rua_stage3/serve.py",
        )
    ]
    return rua_runs.source() | {
        str(p.relative_to(ROOT)): sha256(p.read_bytes()).hexdigest()
        for p in sorted(files)
    }


def manifest(model, mode, split):
    v = dict(
        release=model,
        profile=checkpoint.profile(model),
        server=checkpoint.spec(model),
        sources=sources(),
        hz=HZ,
        start=START,
        horizon=HORIZON,
        age_ns=MAX_NS,
        mode=mode,
        packages={
            p: packages.version(p)
            for p in ("numpy", "opencv-python", "Pillow", "mujoco")
        },
    )
    return json.loads(
        json.dumps(dict(split=split, version=v, cases=list(cases(split))))
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--register", nargs="+", choices=checkpoint.PROFILES)
    ap.add_argument("--model", choices=checkpoint.PROFILES)
    ap.add_argument("--mode", choices=MODES)
    ap.add_argument("--split", choices=SEEDS)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--server", type=Path)
    ap.add_argument("--prior", type=Path)
    ap.add_argument("--lock", type=Path)
    ap.add_argument("--resume", action="store_true")
    a = ap.parse_args()
    cv2.setNumThreads(1)
    if a.register:
        rua_runs.store(
            a.out,
            dict(
                when=datetime.now(timezone.utc).isoformat(),
                groups={
                    m + "-" + k: digest(manifest(m, k, "new"))
                    for m in a.register
                    for k in MODES
                },
                design="Six new layouts, directions, object shapes and phrasing. Last uses one image, bound also receives visual displacement, live keeps the same request and follows the measured landmark. All re-measure between grasps. Compare force-driven motion, instruction change, both, no change and cancellation separately. Score first and second lift, transfer order, first goal before perturbation, relative error for final six ticks <= 12 mm, no other movements > 12 mm, local verification, edits and required force delivered. Cancellation must retain the first placement with no second close or subsequent stale command. Missing events or runs count as failure.",
            ),
        )
        return
    if not all((a.model, a.mode, a.split, a.server)):
        ap.error("Specify model, mode, split and server")
    m = manifest(a.model, a.mode, a.split)
    if a.split != "dev":
        if not a.prior or not a.lock:
            ap.error("Missing development run or registration")
        prior = json.loads((a.prior / "manifest.json").read_bytes())
        if prior != manifest(a.model, a.mode, "dev") or not all(
            (a.prior / f"{i:03}/record.json").exists()
            for i in range(len(prior["cases"]))
        ):
            raise ValueError("Development panel incomplete or changed")
        if json.loads(a.lock.read_bytes())["groups"][a.model + "-" + a.mode] != digest(
            m
        ):
            raise ValueError("Design mismatch")
    if checkpoint.verify(a.model, a.server) != m["version"]["server"]:
        raise ValueError("Unexpected model")
    start = rua_runs.begin(a.out, m, a.resume)
    for i, case in enumerate(m["cases"]):
        if i < start:
            continue
        if sources() != m["version"]["sources"]:
            raise ValueError("Changed source")
        folder = a.out / f"{i:03}"
        folder.mkdir()
        rec = play(case, m["version"]["profile"], a.mode)
        rua_runs.store(folder / "record.json", rec)
        print(
            i,
            case["name"],
            rec["status"],
            [q["text"] for q in rec["requests"]],
            len(rec["ticks"]),
            rec["events"][-1].get("reason"),
            len(rec["impulses"]),
            flush=True,
        )
    if sources() != m["version"]["sources"]:
        raise ValueError("Changed source")


if __name__ == "__main__":
    main()
