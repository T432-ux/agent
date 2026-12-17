"""Paired simulation of pushing a previously unmodelled planar footprint."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys
from time import monotonic_ns

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE.parent), str(HERE.parent / "rua_stream")]
import cv2  # noqa:E402
import mujoco as mj  # noqa:E402
import numpy as np  # noqa:E402
import scipy  # noqa:E402
from rua_slide.fixture import cases, Trial  # noqa:E402
from rua_slide.policy import MODES, HORIZON, MAX_PUSHES, execute  # noqa:E402
from rua_runs import begin, store  # noqa:E402


def files():
    items = [
        *sorted(HERE.glob("*.py")),
        *(HERE.parent / "rua_stream" / k for k in ("control.py", "world.py")),
        HERE.parent / "rua_runs.py",
    ]
    return {str(f.relative_to(ROOT)): sha256(f.read_bytes()).hexdigest() for f in items}


def manifest(split):
    return json.loads(
        json.dumps(
            dict(
                version=dict(
                    sources=files(),
                    dependencies=dict(
                        mujoco=mj.__version__,
                        cv=cv2.__version__,
                        numpy=np.__version__,
                        scipy=scipy.__version__,
                    ),
                    hz=20,
                    step_seconds=0.002,
                    max_steps=HORIZON,
                    max_contacts=MAX_PUSHES,
                    center_mm=8,
                    yaw_deg=8,
                    lift_mm=10,
                    stable_frames=6,
                    required="aligned report, valid placement, release, no lift, returned hand",
                ),
                split=split,
                cases=list(cases(split)),
                modes=list(MODES),
            )
        )
    )


def run(c, mode):
    with Trial(c) as w:
        initial = dict(object=w.state(), hand=w.read().tolist())
        rows = []

        def act(q, phase):
            lo, hi = w.advance(q)
            rows.append(
                dict(
                    action=q.tolist(),
                    phase=phase,
                    object=w.state(),
                    hand=w.read().tolist(),
                    bottom=lo,
                    top=hi,
                )
            )

        w.view()
        start = monotonic_ns()
        result = execute(mode, w.view, w.read, act)
        t = monotonic_ns()
        return dict(
            mode=mode,
            initial=initial,
            rows=rows,
            result=result,
            elapsed_ms=round((t - start) / 1e6, 3),
        )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--register", action="store_true")
    ap.add_argument("--protocol", type=Path)
    ap.add_argument("--split", choices=("dev", "new"))
    ap.add_argument("--resume", action="store_true")
    a = ap.parse_args()
    cv2.setNumThreads(1)
    if a.register:
        plan = dict(
            date=datetime.now(timezone.utc).isoformat(),
            batches={k: manifest(k) for k in ("dev", "new")},
        )
        store(a.out, plan)
        return
    if not a.split or not a.protocol:
        ap.error("Missing experiment registration")
    target = json.loads(a.protocol.read_bytes())["batches"][a.split]
    if target != manifest(a.split):
        raise ValueError("Registration mismatch")
    first = begin(a.out, target, a.resume)
    for i, c in enumerate(target["cases"][first:], first):
        if target["version"]["sources"] != files():
            raise ValueError("Source changed")
        d = a.out / f"{i:03}"
        d.mkdir()
        # Rotate condition order across layouts to avoid a fixed timing advantage.
        order = MODES[i % len(MODES) :] + MODES[: i % len(MODES)]
        rows = [run(c, mode) for mode in order]
        if target["version"]["sources"] != files():
            raise ValueError("Source changed")
        store(d / "record.json", rows)
        print(
            i,
            c["name"],
            [(e["mode"], e["result"]["status"], e["result"]["steps"]) for e in rows],
            flush=True,
        )


if __name__ == "__main__":
    main()
