"""Use measured controls before choosing the method, on the same mixed LIBERO splits."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_unified import evaluate as grid  # noqa: E402
from rua_desk.point import play  # noqa: E402
from rua_mix_runner import run  # noqa: E402


def inputs():
    extra = [
        HERE.parent / "rua_mix_runner.py",
        HERE.parent / "rua_palette/controls.py",
        *sorted(HERE.glob("*.py")),
    ]
    return grid.inputs() | {
        str(p.relative_to(grid.ROOT)): sha256(p.read_bytes()).hexdigest() for p in extra
    }


def manifest(model, split):
    m = grid.manifest(model, split)
    m["version"].update(
        sources=inputs(),
        tools=dict(B="sweep", R="metric", A="actions"),
        views=dict(survey=1344, close=1344, side=1280, wrist=448),
        selection="Joint tool and argument selection on measured tags. One correction after rejection, before motion only. Decline is final. Repeated rejected command never moves. Pickers preserve their own image decision.",
    )
    return m


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--group", nargs="+", choices=grid.GROUPS, required=True)
    ap.add_argument("--server", type=Path)
    ap.add_argument("--model", choices=grid.checkpoint.PROFILES)
    ap.add_argument("--protocol", type=Path)
    ap.add_argument("--register", nargs="+", choices=grid.checkpoint.PROFILES)
    ap.add_argument("--resume", action="store_true")
    a = ap.parse_args()
    grid.cv2.setNumThreads(1)
    if not a.register:
        return run(a, panels=grid.panels, manifest=manifest, inputs=inputs, play=play)
    if "dev" in a.group:
        raise ValueError("Development examples must be kept separate")
    ids = {
        grid.key(model, s): grid.study.digest(manifest(model, s))
        for model in a.register
        for g in a.group
        for s in grid.panels(g)
    }
    grid.rua_runs.store(
        a.out,
        dict(
            when=datetime.now(timezone.utc).isoformat(),
            groups=ids,
            targets="Pair by suite, task and state to the matching two-stage deployment. Primary measure final native. Report last ten, confirmed and stable without other movement, false confirmations, action costs, revision transitions and all abstentions. Include initial sensing costs.",
        ),
    )
    print(len(ids), "locked", grid.study.digest(grid.read(a.out)))


if __name__ == "__main__":
    main()
