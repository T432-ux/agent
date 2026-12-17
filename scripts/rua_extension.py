"""Complete LIBERO-90 without re-running state zero or modifying the mixed controller."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import random

from rua_unified import evaluate as grid
from rua_mix_runner import run

PARTS = tuple(f"extra-{i:02}" for i in range(50))
GROUPS = {
    "fill": PARTS[:1],
    "near": PARTS[1:5],
    "far": PARTS[45:],
    "middle": PARTS[5:45],
}


def panels(group):
    if group in PARTS:
        return [group]
    return GROUPS[group]


def cases(split):
    if split not in PARTS:
        raise ValueError("Invalid LIBERO-90 panel")
    j = int(split[-2:])
    ids = range(90) if j else sorted(grid.EARLIER.difference(grid.DEV))
    rows = [("libero_90", task, j) for task in ids]
    random.Random(70321 + j).shuffle(rows)
    return rows


def inputs():
    return grid.inputs() | {
        str(p.relative_to(grid.ROOT)): sha256(p.read_bytes()).hexdigest()
        for p in (Path(__file__).resolve(), grid.HERE.parent / "rua_mix_runner.py")
    }


def manifest(model, split):
    m = grid.manifest(model, "dev")
    m["version"]["sources"] = inputs()
    m.update(split=split, tasks=[grid.task_input(*c)[0] for c in cases(split)])
    return m


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--group", nargs="+", choices=[*GROUPS, *PARTS], required=True)
    ap.add_argument("--server", type=Path)
    ap.add_argument("--model", choices=grid.checkpoint.PROFILES)
    ap.add_argument("--protocol", type=Path)
    ap.add_argument("--register", nargs="+", choices=grid.checkpoint.PROFILES)
    ap.add_argument("--resume", action="store_true")
    a = ap.parse_args()
    grid.cv2.setNumThreads(1)
    blocks = [part for g in a.group for part in panels(g)]
    if len(blocks) != len(set(blocks)):
        ap.error("Duplicate panels")
    if not a.register:
        if not a.protocol:
            ap.error("Missing protocol")
        return run(a, panels=panels, manifest=manifest, inputs=inputs, play=grid.play)
    ids = {
        grid.key(model, s): grid.study.digest(manifest(model, s))
        for model in a.register
        for s in blocks
    }
    grid.rua_runs.store(
        a.out,
        dict(
            when=datetime.now(timezone.utc).isoformat(),
            groups=ids,
            targets="Complete state 0 with 9 prior tasks. Keep the original 14 pilot and 67 transfer cases. Report all 90 tasks for each other complete state, then each 50-state task and the 4500 total only on complete coverage. Report all refusals, native, stable, confirmed with no other motion, false confirmations and costs. Do not combine releases.",
        ),
    )
    print(len(ids), "locked", grid.study.digest(grid.read(a.out)))


if __name__ == "__main__":
    main()
