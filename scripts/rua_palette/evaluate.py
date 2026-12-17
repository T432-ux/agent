"""Compare grounded action menus with the same contact controller and sensor budget."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "rua_affordance"))
import suite  # noqa: E402
from rua_palette.controls import select  # noqa: E402
from rua_runs import begin, store  # noqa: E402

MODE = "actions"
GROUPS = ("dev", "goals", "mixed", "transfer")


def sources():
    code = [HERE / name for name in ("controls.py", "evaluate.py")]
    return suite.sources() | {
        str(path.relative_to(suite.ROOT)): sha256(path.read_bytes()).hexdigest()
        for path in code
    }


def manifest(model, mode, part):
    if mode != MODE:
        raise ValueError("Expected an action menu")
    m = suite.manifest(model, "metric", part)
    m["version"].update(mode=mode, sources=sources())
    return m


def register(a):
    if "dev" in a.group:
        raise ValueError("Cannot register development")
    groups = {}
    for model in a.register:
        for group in a.group:
            (part,) = suite.panels(group)
            name = "-".join([model, MODE, part])
            if name in groups:
                raise ValueError("Duplicate panel")
            groups[name] = suite.study.digest(manifest(model, MODE, part))
    store(
        a.out,
        dict(
            when=datetime.now(timezone.utc).isoformat(),
            groups=groups,
            question="Same RGB, geometry, profile, and contact policy as the metric panel. Show typed action menus with measured eligibility, handle ranks and descriptive arguments.",
            protocol="Count all refusals, unresolved operations, motion and time failures. Compare paired strict outcomes, native last state, foreign motion, false confirmations and time to act. These are shared development and comparison states, not independent validation of new tasks.",
        ),
    )


def read(path):
    return json.loads(path.read_bytes())


def run(a):
    if not (a.server and a.model and len(a.group) == 1):
        raise ValueError("Run one panel per service")
    (part,) = suite.panels(a.group[0])
    m = manifest(a.model, MODE, part)
    if part != "dev":
        if not (a.lock and a.prior):
            raise ValueError("Need registration and completed development")
        dev = manifest(a.model, MODE, "dev")
        if dev != read(a.prior / "manifest.json") or not all(
            (a.prior / f"{i:03}" / f"{name}.json").is_file()
            for i in range(len(dev["tasks"]))
            for name in ("public", "trace", "judge")
        ):
            raise ValueError("Development records missing or changed")
        key = "-".join([a.model, MODE, part])
        if read(a.lock)["groups"][key] != suite.study.digest(m):
            raise ValueError("Unregistered panel")
    if suite.checkpoint.verify(a.model, a.server) != m["version"]["server"]:
        raise ValueError("Wrong model")
    suite.cv2.setNumThreads(1)
    start = begin(a.out, m, a.resume)
    for i, t in enumerate(m["tasks"]):
        if i < start:
            continue
        if sources() != m["version"]["sources"]:
            raise ValueError("Program changed")
        d = a.out / f"{i:03}"
        d.mkdir()
        with suite.trial(d, t) as env:
            p = suite.play(
                t["language"],
                m["version"]["profile"],
                MODE,
                env.state,
                env.photo,
                env.advance,
                decide=select,
            )
            store(d / "public.json", p)
        print(
            part,
            i,
            t["index"],
            t["state"],
            [q["buttons"] for q in p["requests"]],
            p["status"],
            p["reason"],
            len(env.trace),
            env.privileged[-1]["native"],
            flush=True,
        )
    if sources() != m["version"]["sources"]:
        raise ValueError("Program changed")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    models = ap.add_mutually_exclusive_group(required=True)
    models.add_argument("--register", nargs="+", choices=suite.checkpoint.PROFILES)
    models.add_argument("--model", choices=suite.checkpoint.PROFILES)
    ap.add_argument("--group", nargs="+", required=True, choices=GROUPS)
    ap.add_argument("--server", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--prior", type=Path)
    ap.add_argument("--lock", type=Path)
    ap.add_argument("--resume", action="store_true")
    a = ap.parse_args()
    if a.register:
        register(a)
    else:
        run(a)


if __name__ == "__main__":
    main()
