"""Local screen control benchmark. No IK, placement service, or precomputed path for the policy."""

import argparse
from collections import deque
from datetime import datetime, timezone
from hashlib import sha256
import importlib.metadata as packages
import json
from pathlib import Path
import sys
import threading
import time


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [
    str(ROOT / p)
    for p in ("src", "scripts", "scripts/rua_stream", "scripts/rua_transfer")
]

import rua_runs  # noqa: E402
import cv2  # noqa: E402
from challenges import panel, SEEDS  # noqa: E402
from driver import Pilot, TURN_LIMIT, MAX_AGE  # noqa: E402
from pad import fonts  # noqa: E402
from reader import MODES  # noqa: E402
from observe import measure  # noqa: E402
from serve_models import verify, PROFILES, spec  # noqa: E402
from world import Layout, World, HZ  # noqa: E402

NS = 1_000_000_000 // HZ
HORIZON = 390


def write(path, value):
    with path.open("x", encoding="utf8") as f:
        json.dump(value, f, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        f.write("\n")


def read(path):
    return json.loads(path.read_bytes())


def sources():
    paths = [
        HERE / f"{module}.py"
        for module in ("match", "driver", "reader", "challenges", "pad", "receipt")
    ]
    paths += [
        ROOT / "scripts/rua_stream" / (module + ".py")
        for module in ("control", "world", "observe", "decide")
    ]
    paths += [
        ROOT / k
        for k in (
            "src/gpt_g1/g1_perception.py",
            "scripts/rua_stage3/serve.py",
            "scripts/rua_transfer/serve_models.py",
        )
    ]
    return rua_runs.source() | {
        str(p.relative_to(ROOT)): sha256(p.read_bytes()).hexdigest()
        for p in sorted(paths)
    }


def version(profile, mode):
    return dict(
        profile=profile,
        server=spec(profile),
        sources=sources(),
        fonts=fonts(),
        packages={
            k: packages.version(k)
            for k in ("mujoco", "Pillow", "opencv-python", "numpy")
        },
        mode=mode,
        max_turns=TURN_LIMIT,
        horizon=HORIZON,
        hz=HZ,
        max_age_ns=MAX_AGE,
    )


def manifest(split, profile, mode):
    return dict(
        version=version(profile, mode),
        cases=panel(split),
        seed=SEEDS[split],
        split=split,
    )


def digest(item):
    return sha256(
        json.dumps(item, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def register(path):
    write(
        path,
        dict(
            when=datetime.now(timezone.utc).isoformat(),
            arms={
                p + "-" + m: digest(manifest("test", p, m))
                for p in PROFILES
                for m in MODES
                if m != "axis"
            },
            pilot_only=["axis"],
            design="All operators receive identical initial pixels within each layout. Contrast buttons read only from pixels with an added keyboard legend. Actions are routed through the actual hit rectangles with no target-dependent adjustment. Four new layouts. Twelve model decisions at most. Count cancellation, superseded input, pose matching and contact lift separately.",
        ),
    )


def play(case, folder, profile, mode):
    def save(i, img):
        (folder / f"screen-{i:02}.png").write_bytes(img)

    session = Pilot(case["seed"], profile, mode, display=save)
    records = []
    update = deque()
    timer = None
    change = None
    try:
        with World(Layout.parse(case["scene"])) as w:
            # Compile the renderer before timed exposures.
            w.view("wrist", False)
            w.view()

            def deliver():
                update.append((case["update"], time.monotonic_ns()))

            deadline = time.monotonic_ns()
            tails = 0
            for tick in range(HORIZON):
                when = time.monotonic_ns()
                actual = w.read()
                before = w.truth().tolist()
                shot = measure(tick, when, w.view())
                msg = None
                if not tick:
                    msg = case["instruction"], when
                elif update:
                    msg = update.popleft()
                    change["at"] = msg[1]
                    change["tick"] = tick
                cmd = session.step(
                    shot, lambda: w.view("wrist", False), actual, message=msg
                )
                if tick == 0 and case["update"]:
                    delay = case["due_ms"] / 1000
                    change = dict(due=time.monotonic_ns() + case["due_ms"] * 1_000_000)
                    timer = threading.Timer(delay, deliver)
                    timer.start()
                issued = time.monotonic_ns()
                w.step(cmd)
                records.append(
                    dict(
                        tick=tick,
                        start=when,
                        shot=shot.fingerprint,
                        actual=actual.tolist(),
                        poses=before,
                        command=cmd.tolist(),
                        issued=issued,
                        phase=session.phase,
                        epoch=session.epoch,
                        end=time.monotonic_ns(),
                    )
                )
                if session.terminal:
                    tails += 1
                    if tails >= 7:
                        break
                deadline = max(deadline + NS, time.monotonic_ns())
                time.sleep(max(0, (deadline - time.monotonic_ns()) / 1e9))
            if not session.terminal:
                session.terminate("timeout")
    finally:
        if timer:
            timer.join()
        session.close()
    return dict(
        status=session.terminal,
        events=session.events,
        requests=session.requests,
        change=change,
        ticks=records,
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--split", default="dev", choices=SEEDS)
    ap.add_argument("--profile", choices=PROFILES)
    ap.add_argument("--mode", choices=MODES)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--lock", type=Path)
    ap.add_argument("--prior", type=Path)
    ap.add_argument("--server", type=Path)
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--register", action="store_true")
    a = ap.parse_args()
    if a.register:
        register(a.out)
        return
    if not a.profile or not a.server or not a.mode:
        ap.error("Specify a profile, mode and server")
    cv2.setNumThreads(1)
    m = manifest(a.split, a.profile, a.mode)
    if a.split != "dev":
        if not a.lock or not a.prior:
            ap.error("Provide both the development batch and the frozen registration")
        prior = read(a.prior / "manifest.json")
        if not (
            prior["version"] == m["version"]
            and prior["split"] == "dev"
            and all(
                (a.prior / f"{i:03}" / "record.json").exists()
                for i in range(len(prior["cases"]))
            )
            and read(a.lock)["arms"][a.profile + "-" + a.mode] == digest(m)
        ):
            raise ValueError("Protocol drift")
    if verify(a.profile, a.server) != m["version"]["server"]:
        raise ValueError("Unverified model")
    start = rua_runs.begin(a.out, m, a.resume)
    for i, c in enumerate(m["cases"]):
        if i < start:
            continue
        if sources() != m["version"]["sources"]:
            raise ValueError("Changed runtime")
        folder = a.out / f"{i:03}"
        folder.mkdir()
        record = play(c, folder, a.profile, a.mode)
        write(folder / "record.json", record)
        presses = [
            (e["action"], e["requested"])
            for e in record["events"]
            if e["kind"] == "press"
        ]
        print(i, c["name"], record["status"], len(record["ticks"]), presses, flush=True)
    if sources() != m["version"]["sources"]:
        raise ValueError("Source drift")


if __name__ == "__main__":
    main()
