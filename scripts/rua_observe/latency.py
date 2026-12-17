"""Compare on-demand and advance visual preparation for exactly the same request."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import random
import sys
from time import monotonic_ns, sleep

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "scripts/rua_affordance")]
import suite  # noqa:E402
from rua_unified import evaluate as grid  # noqa:E402
from rua_desk.point import expose  # noqa:E402
from rua_focus.experiment import camera  # noqa:E402
from rua_observe.current import Exposure, prepare  # noqa:E402
from rua_runs import store  # noqa:E402
from verify_rua_transfer import read, digest, fingerprint  # noqa:E402
import numpy as np  # noqa:E402

ACTORS = ("actions-dev-27b-a", "actions-transfer-27b-a")
AHEAD_NS = 300_000_000
MAX_AGE = 1_500_000_000
SEED = 547719


def sources():
    return grid.inputs() | {
        str(p.relative_to(ROOT)): fingerprint(p)
        for p in [
            *HERE.glob("*.py"),
            ROOT / "scripts/rua_focus/experiment.py",
            ROOT / "scripts/rua_desk/point.py",
            ROOT / "scripts/rua_palette/controls.py",
        ]
    }


def schedule(counts):
    rng = random.Random(SEED)
    result = []
    for g, n in zip(ACTORS, counts, strict=True):
        for i in range(n):
            options = ["original", "shared", "advance"]
            rng.shuffle(options)
            result.append(dict(actor=g, i=i, order=options))
    rng.shuffle(result)
    return result


def plan(root):
    manifests = [read(root / k / "manifest.json") for k in ACTORS]
    return dict(
        protocol="Measure CPU work up to packet construction. No inference or robot action. Same 1344 RGB-D, state, timing clock, menu, words and alias. Compare original, projection shared within the exposure, or start in a worker 300 ms before the instruction becomes available. Record preview age violations, end-to-end CPU time, command wait and exact scene/request equality. Do not use output as a success-rate measurement.",
        seed=SEED,
        ahead_ns=AHEAD_NS,
        max_age_ns=MAX_AGE,
        sources=sources(),
        order=schedule([len(a["tasks"]) for a in manifests]),
        actors={g: digest(m) for g, m in zip(ACTORS, manifests, strict=True)},
        versions=manifests[0]["version"]["versions"],
    )


def describe(result):
    scene, failure, (request, meta) = result
    serialized = json.dumps(request, ensure_ascii=False, separators=(",", ":")).encode()
    return dict(
        measurement=digest(scene.dump()),
        failure=failure,
        meta=digest(meta),
        request=sha256(serialized).hexdigest(),
    )


def measure(f, h, words, order, pool):
    times = {}
    outputs = {}
    for style in order:
        start = monotonic_ns()
        released = start
        if style == "original":
            output = expose(f, h, words, "27b", None)
            finished = monotonic_ns()
        else:
            if style == "shared":
                output = expose(Exposure(f), h, words, "27b", None)
                finished = monotonic_ns()
            else:

                def work():
                    current = Exposure(f)
                    view = prepare(current, h, "27b", None, 0, start)
                    return current, view, monotonic_ns()

                job = pool.submit(work)
                remaining = (start + AHEAD_NS - monotonic_ns()) / 1e9
                if remaining > 0:
                    sleep(remaining)
                released = monotonic_ns()
                current, prepared, finished = job.result()
                try:
                    output = prepared.bind(
                        current, h, words, "27b", None, 0, max_age_ns=MAX_AGE
                    )
                except ValueError as exc:
                    if str(exc) != "Expired view":
                        raise
                    output = None
        end = monotonic_ns()
        outputs[style] = None if output is None else describe(output)
        times[style] = dict(start=start, released=released, ready=finished, end=end)
    # Not timed: test all projected pixels at their original precision.
    reference = f.points()
    direct = Exposure(f).points()
    if reference.dtype != direct.dtype or reference.tobytes() != direct.tobytes():
        raise ValueError("Changed deprojection")
    if outputs["original"] != outputs["shared"] or outputs["advance"] not in (
        None,
        outputs["original"],
    ):
        raise ValueError("Changed action menu or transmitted prompt")
    return dict(
        frame=f.fingerprint,
        points=sha256(reference.tobytes()).hexdigest(),
        hand=digest(h.tolist()),
        timing=times,
        outputs=outputs,
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--actors", type=Path, required=True)
    ap.add_argument("--register", action="store_true")
    ap.add_argument("--shard", type=int, nargs=2, default=(0, 1))
    a = ap.parse_args()
    suite.cv2.setNumThreads(1)
    p = plan(a.actors)
    if a.register:
        a.out.mkdir()
        store(
            a.out / "protocol.json",
            dict(when=datetime.now(timezone.utc).isoformat(), plan=p),
        )
        return
    if read(a.out / "protocol.json")["plan"] != p or not 0 <= a.shard[0] < a.shard[1]:
        raise ValueError("Invalid group")
    with ThreadPoolExecutor(max_workers=1) as pool:
        for i, row in enumerate(p["order"]):
            if i % a.shard[1] != a.shard[0]:
                continue
            if p["sources"] != sources():
                raise ValueError("Source changed")
            dest = a.out / f"{i:03}.json"
            if dest.exists():
                continue
            d = a.actors / row["actor"] / f"{row['i']:03}"
            tr = read(d / "trace.json")
            h = np.array(tr["controls"][9]["proprio"])
            raw = camera(d)
            f = replace(raw, step=int(raw.step))
            if f.fingerprint != tr["frames"][0]["fingerprint"]:
                raise ValueError("Changed input")
            record = measure(
                f, h, read(d / "public.json")["instruction"], row["order"], pool
            )
            store(dest, record)
            print(
                i,
                row["actor"],
                row["i"],
                {
                    k: round((q["end"] - q["released"]) / 1e6)
                    for k, q in record["timing"].items()
                },
                record["outputs"]["advance"] is not None,
                flush=True,
            )


if __name__ == "__main__":
    main()
