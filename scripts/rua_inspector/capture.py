"""Re-sense completed motion traces off-line. No replay of model decisions.

Capture two calibrated cameras at the first and final instant, and two
intermediate front exposures. Only the replay harness sees the state ID.
"""

import argparse
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import sys

from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_unified import evaluate as grid  # noqa: E402
from rig import render  # noqa: E402
from sensing import support  # noqa: E402

PAUSES = ("settle", "select", "infer")


def cadence(trace):
    active = [s["step"] for s in trace if s["phase"] not in PAUSES]
    if not active:
        return ()
    a, b = active[0], len(trace)
    return 10, a + (b - a) // 3, a + 2 * (b - a) // 3, b


def sources():
    me = Path(__file__).resolve()
    return grid.inputs() | {
        str(me.relative_to(grid.ROOT)): sha256(me.read_bytes()).hexdigest()
    }


def acquire(t, tr, dest):
    import numpy as np

    trace = tr["controls"]
    ticks = cadence(trace)
    if not ticks:
        raise ValueError("Only re-sense actual motions")
    shots = {}

    def snap(key, f):
        data = BytesIO()
        Image.fromarray(f.rgb).save(data, format="PNG", compress_level=3)
        path = dest / (key + ".png")
        with path.open("xb") as output:
            output.write(data.getvalue())
        shots[key] = dict(
            step=f.step, frame=f.fingerprint, photo=sha256(data.getvalue()).hexdigest()
        )

    with grid.trial(dest, t) as arm:
        if len(arm.trace) != 10:
            raise ValueError("Initial exposure moved")
        front = arm.capture("survey")
        snap("first", front)
        try:
            plane = support(front.points())
        except ValueError as exc:
            if str(exc) not in (
                "Uncertain table height",
                "Insufficient visible workspace",
            ):
                raise
            plane = None

        def side(tag):
            if plane is None:
                return
            f = render(arm._env.sim, "right", len(arm.trace), plane, size=448)
            snap(tag, f)

        side("start_side")
        for row in trace[10:]:
            action = arm.advance(row["action"], row["phase"])
            if not np.array_equal(action, row["proprio"]):
                raise ValueError("Robot feedback diverged")
            for tick, tag in zip(ticks[1:], ("early", "late", "last"), strict=True):
                if len(arm.trace) == tick:
                    snap(tag, arm.capture("survey"))
        side("end_side")
        if arm.trace != trace:
            raise ValueError("Actions or proprioception changed")
    return shots


def capture(root, out, shard=0, shards=1):
    if not 0 <= shard < shards:
        raise ValueError("Invalid shard")
    m = grid.read(root / "manifest.json")
    if any(m["version"]["sources"].get(k) != h for k, h in grid.inputs().items()):
        raise ValueError("Capture and recorded policy versions disagree")
    frozen = sources()
    for i, t in enumerate(m["tasks"]):
        if i % shards != shard:
            continue
        src = root / f"{i:03}"
        tr = grid.read(src / "trace.json")
        if not cadence(tr["controls"]):
            continue
        folder = out / root.name / f"{i:03}"
        if (folder / "measure.json").is_file():
            info = grid.read(folder / "measure.json")
            if info["sources"] != frozen or info["trace"] != grid.study.digest(tr):
                raise ValueError("Changed earlier capture")
            continue
        folder.mkdir(parents=True)
        photos = acquire(t, tr, folder)
        # Audit only after capturing all public frames. No scoring feedback
        # can influence camera placement, times or the order of inference.
        if grid.read(src / "judge.json") != grid.read(folder / "judge.json"):
            raise ValueError("Independent motion replay diverged")
        if sources() != frozen:
            raise ValueError("Code changed during capture")
        grid.rua_runs.store(
            folder / "measure.json",
            dict(
                sources=frozen,
                trace=grid.study.digest(tr),
                photos=photos,
            ),
        )
        print(root.name, i, len(tr["controls"]), len(photos), flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, nargs="+", required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--shard", type=int, default=0)
    ap.add_argument("--shards", type=int, default=1)
    a = ap.parse_args()
    grid.cv2.setNumThreads(1)
    for root in a.root:
        capture(root, a.out, a.shard, a.shards)


if __name__ == "__main__":
    main()
