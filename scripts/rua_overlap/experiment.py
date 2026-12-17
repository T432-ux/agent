"""Preregister or run the concurrent simulation. No labels or scopes are cached."""

import argparse
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE.parent))
from rua_desk import experiment as desk  # noqa:E402
from rua_overlap import agent  # noqa:E402
from rua_scope import experiment as spec  # noqa:E402
from rua_mix_runner import run  # noqa:E402
from verify_rua_transfer import fingerprint, read, digest  # noqa:E402

grid = desk.grid
MODES = ("ahead", "checked")


def inputs():
    return (
        desk.inputs()
        | spec.sources()
        | {
            str(p.relative_to(ROOT)): fingerprint(p)
            for p in [
                *sorted(HERE.glob("*.py")),
                HERE.parent / "rua_preview/session.py",
                HERE.parent / "rua_observe/current.py",
            ]
        }
    )


def manifest(model, split, *, mode):
    if mode not in MODES:
        raise ValueError("Invalid mode")
    m = desk.manifest(model, split)
    m["version"].update(
        sources=inputs(),
        preview=mode,
        lead_ns=agent.LEAD,
        age_ns=agent.MAX_AGE,
        reader=spec.reader.version("4b") if mode == "checked" else None,
        selection="Joint picker or program. Capture first frame before the instruction. At release, start the independent CPU destination check in checked mode and ask the visual model once the fresh packet is ready. During selection advance holds at 20 Hz. Never accept an expired first choice. A conflicting picker cannot move. At most one ordinary joint selection after a pre-motion refusal. Only the visual model proposes actions.",
    )
    return m


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--group", nargs="+", choices=grid.GROUPS, required=True)
    ap.add_argument("--mode", choices=MODES, required=True)
    ap.add_argument("--server", type=Path)
    ap.add_argument("--reader", type=Path)
    ap.add_argument("--model", choices=grid.checkpoint.PROFILES)
    ap.add_argument("--protocol", type=Path)
    ap.add_argument("--register", nargs="+", choices=grid.checkpoint.PROFILES)
    ap.add_argument("--resume", action="store_true")
    a = ap.parse_args()
    grid.cv2.setNumThreads(1)
    build = partial(manifest, mode=a.mode)
    if a.register:
        if "dev" in a.group:
            raise ValueError("Development is separate")
        groups = {
            grid.key(model, s): digest(build(model, s))
            for model in a.register
            for g in a.group
            for s in grid.panels(g)
        }
        grid.rua_runs.store(
            a.out,
            dict(
                when=datetime.now(timezone.utc).isoformat(),
                groups=groups,
                targets="Same original tasks, same 520-step budget. Primary last native. Also require local evidence, last ten and no wrong movement. Compare strict successes, false confirmations, first motion after the instruction and after camera start, overlap of independent inference, stale refusals, withdrawals and revisions. Paired layout comparison, no claim of novel wording.",
            ),
        )
        print(len(groups), digest(read(a.out)))
        return
    if a.mode == "checked":
        if not a.reader:
            ap.error("The independent live CPU reader is required")
        spec.reader.verify("4b", a.reader)
    start = partial(agent.initial, check=a.mode == "checked")
    run(
        a,
        panels=grid.panels,
        manifest=build,
        inputs=inputs,
        play=partial(agent.play, start=start),
    )


if __name__ == "__main__":
    main()
