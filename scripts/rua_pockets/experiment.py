"""Matched part selection. A specialist experiment. All instructions remain unedited."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import random
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_unified import evaluate as grid  # noqa: E402
from rua_pockets.operate import play  # noqa: E402

PANELS = ("labels", "buttons")
SPLITS = ("dev", "previous", "early", "late", "middle")
TARGETS = (("libero_10", 5),) + tuple(
    ("libero_90", i) for i in (73, 74, 75, 78, 79, 80, 81, 82, 83)
)


def schedule(split):
    if split == "dev":
        return [(*TARGETS[0], 0)]
    if split == "previous":
        cells = [(*t, 0) for t in TARGETS[1:]]
    else:
        states = {"early": range(1, 5), "late": range(45, 50), "middle": range(5, 45)}
        cells = [(*t, j) for t in TARGETS for j in states[split]]
    random.Random(123728).shuffle(cells)
    return cells


def inputs():
    return grid.inputs() | {
        str(p.relative_to(grid.ROOT)): sha256(p.read_bytes()).hexdigest()
        for p in sorted(HERE.glob("*.py"))
    }


def manifest(model, panel, split):
    profile = grid.checkpoint.profile(model)
    core = grid.study.version(profile, "metric")
    return dict(
        split=split,
        tasks=[grid.task_input(*k)[0] for k in schedule(split)],
        version=dict(
            release=model,
            profile=profile,
            endpoint=grid.checkpoint.spec(model),
            panel=panel,
            sources=inputs(),
            libero=core["libero"],
            versions=core["versions"],
            step_limit=grid.HORIZON,
            settle=grid.SETTLE,
            hz=20,
            views=dict(look=448, close=1344, side=1280, wrist=448),
        ),
    )


def run(a):
    if not a.model or not a.server or ("dev" in a.split and a.split != ["dev"]):
        raise ValueError("Specify a model and run development separately")
    if grid.checkpoint.verify(a.model, a.server) != grid.checkpoint.spec(a.model):
        raise ValueError("Deployment mismatch")
    reg = grid.read(a.protocol)["groups"] if a.protocol else {}
    for split in a.split:
        for mode in a.panel:
            key = f"{a.model}-{mode}-{split}"
            m = manifest(a.model, mode, split)
            if split != "dev" and reg.get(key) != grid.study.digest(m):
                raise ValueError("Run is missing or differs from preregistration")
            root = a.out / key
            first = grid.rua_runs.begin(root, m, a.resume and root.exists())
            for i, t in enumerate(m["tasks"][first:], first):
                if inputs() != m["version"]["sources"]:
                    raise ValueError("Run changed")
                d = root / f"{i:03}"
                d.mkdir()
                with grid.trial(d, t, keep=a.keep) as env:
                    p = play(
                        t["language"],
                        m["version"]["profile"],
                        mode,
                        env.state,
                        env.photo,
                        env.advance,
                    )
                    grid.rua_runs.store(d / "public.json", p)
                print(
                    key,
                    i,
                    t["index"],
                    t["state"],
                    [x["picked"] for x in p["queries"]],
                    p["status"],
                    p["reason"],
                    len(env.trace),
                    env.privileged[-1]["native"],
                    flush=True,
                )
            if inputs() != m["version"]["sources"]:
                raise ValueError("Run changed")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--panel", choices=PANELS, nargs="+", default=PANELS)
    ap.add_argument("--split", choices=SPLITS, nargs="+", required=True)
    ap.add_argument("--register", nargs="+", choices=grid.checkpoint.PROFILES)
    ap.add_argument("--server", type=Path)
    ap.add_argument("--model", choices=grid.checkpoint.PROFILES)
    ap.add_argument("--protocol", type=Path)
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--keep", action="store_true")
    a = ap.parse_args()
    grid.cv2.setNumThreads(1)
    if not a.register:
        return run(a)
    if "dev" in a.split:
        raise ValueError("Only lock trials after development")
    groups = {
        f"{m}-{p}-{s}": grid.study.digest(manifest(m, p, s))
        for m in a.register
        for p in a.panel
        for s in a.split
    }
    grid.rua_runs.store(
        a.out,
        dict(
            when=datetime.now(timezone.utc).isoformat(),
            groups=groups,
            outcomes="All trials. Final native, stable last ten, stable plus local evidence with no unrelated motion over 15 mm, any local evidence contradicted at end, measured direction and elapsed time. Separate dev and prior layouts.",
        ),
    )
    print(len(groups), "locked", grid.study.digest(grid.read(a.out)))


if __name__ == "__main__":
    main()
