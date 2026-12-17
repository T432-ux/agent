"""Freeze a sensor-only screen across LIBERO resets; never score it as task success."""

from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import argparse
import os
import random
import sys

S = Path(__file__).resolve().parent
sys.path[:0] = [str(S), str(S / "rua_unified")]
from rua_unified import evaluate as grid  # noqa: E402
from rua_runs import begin, store, restarts  # noqa: E402
from rua_band.census import inputs  # noqa: E402
from verify_rua_transfer import read, digest  # noqa: E402

HERE = S.parent / "docs/agent-rua/unified/desk/band"
PARTS = ("pilot", "dev", "held")


def panels(split):
    if split == "pilot":
        cases = [("libero_goal", 6, 0), ("libero_90", 4, 0), ("libero_90", 5, 0)]
    elif split == "dev":
        cases = [
            c
            for p in ("mixed-00", "transfer")
            for c in grid.cases(p)
            if c not in panels("pilot")
        ]
    elif split == "held":
        cases = [
            (suite, index, state)
            for state in (41, 42)
            for suite in (*grid.SUITES, "libero_90")
            for index in range(90 if suite == "libero_90" else 10)
        ]
    else:
        raise ValueError("Unknown split")
    random.Random(691099).shuffle(cases)
    return cases


def design():
    plans = {k: panels(k) for k in PARTS}
    if sum(map(len, plans.values())) != len({x for v in plans.values() for x in v}):
        raise ValueError("Overlapping reset")
    source = grid.inputs()
    for path in (
        "survey_rua_band.py",
        "rua_band/surfaces.py",
        "rua_band/census.py",
        "rua_observe/current.py",
    ):
        source[path] = sha256((S / path).read_bytes()).hexdigest()
    return dict(
        code=source,
        software=grid.study.version(grid.checkpoint.profile("27b"), "metric")[
            "versions"
        ],
        cases={k: [list(t) for t in c] for k, c in plans.items()},
        simulator={
            k: os.environ.get(k)
            for k in (
                "GALLIUM_DRIVER",
                "LIBGL_ALWAYS_SOFTWARE",
                "MUJOCO_GL",
                "MUJOCO_EGL_DEVICE_ID",
                "LP_NUM_THREADS",
            )
        },
    )


def verify(root, split):
    meta = read(root / "sensors.json")
    if digest(design()) != digest(meta["design"]):
        raise ValueError("Changed optics or software")
    results = read(root / (split + "-observations.json"))
    steps = results["rows"]
    if (
        results["protocol"] != digest(meta)
        or results["split"] != split
        or results["sha256"] != digest(steps)
    ):
        raise ValueError("Different batch")
    chosen = []
    for i, (case, row) in enumerate(zip(panels(split), steps, strict=True)):
        obs = row["exposure"]
        if grid.task_input(*case)[0] != row["reset"] or obs["step"] != grid.SETTLE:
            raise ValueError("Wrong initial state")
        if obs["event"]["extra"]:
            chosen.append(i)
    if chosen != results["effective"]:
        raise ValueError("Missing an eligible layout")
    return results


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=HERE)
    ap.add_argument("--sign", action="store_true")
    ap.add_argument("--split", choices=PARTS)
    ap.add_argument("--raw", type=Path)
    ap.add_argument("--resume", action="store_true")
    a = ap.parse_args()
    grid.cv2.setNumThreads(1)
    file = a.report / "sensors.json"
    if a.sign:
        if a.raw:
            ap.error("Register separately")
        a.report.mkdir(parents=True, exist_ok=True)
        store(file, dict(when=datetime.now(timezone.utc).isoformat(), design=design()))
        print(digest(read(file)))
        return
    if not a.split:
        ap.error("Missing split")
    meta = read(file)
    if digest(design()) != digest(meta["design"]):
        raise ValueError("Missing or changed protocol")
    if a.raw:
        cases = panels(a.split)
        manifest = dict(
            protocol=digest(meta), split=a.split, cases=[list(k) for k in cases]
        )
        start = begin(a.raw, manifest, a.resume)
        for i, case in enumerate(cases):
            if i < start:
                continue
            folder = a.raw / f"{i:03d}"
            folder.mkdir()
            reset = grid.task_input(*case)[0]
            with TemporaryDirectory() as tmp, grid.trial(Path(tmp), reset) as env:
                view, _, _ = inputs(env.photo, env.state)
            store(folder / "record.json", dict(reset=reset, exposure=view))
            print(
                a.split,
                i,
                len(view["event"]["extra"]),
                view["event"]["reason"],
                flush=True,
            )
        if digest(design()) != digest(meta["design"]):
            raise ValueError("Code changed during screening")
        rows = [read(a.raw / f"{i:03d}/record.json") for i in range(len(cases))]
        eligible = [i for i, r in enumerate(rows) if r["exposure"]["event"]["extra"]]
        store(a.raw / "finished.json", [digest(r) for r in rows])
        store(
            a.report / (a.split + "-observations.json"),
            dict(
                protocol=digest(meta),
                split=a.split,
                rows=rows,
                sha256=digest(rows),
                effective=eligible,
                restarts=restarts(a.raw),
            ),
        )
    result = verify(a.report, a.split)
    print(a.split, len(result["rows"]), len(result["effective"]))


if __name__ == "__main__":
    main()
