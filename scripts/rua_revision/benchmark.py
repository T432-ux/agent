"""Measure corrections with held roles, including a separate robot post-training checkpoint."""

import argparse
from datetime import datetime, timezone
import importlib.metadata as packages
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [
    str(ROOT / path)
    for path in (
        "src",
        "scripts",
        "scripts/rua_stream",
        "scripts/rua_dynamics",
        "scripts/rua_transfer",
    )
]

import rua_runs  # noqa: E402
from rua_revision.guard import RevisionController  # noqa: E402
from rua_revision.panels import SEEDS, cases  # noqa: E402
from rua_revision.checkpoint import profile, spec, verify, PROFILES  # noqa: E402
from trial import play, write, sources, HZ, HORIZON, START, MAX_REQUESTS, MAX_AGE_MS  # noqa: E402
from verify_rua_stream import read, digest, fingerprint, outcome  # noqa: E402

MODES = ("plain", "verify")


def files():
    extra = [
        *HERE.glob("*.py"),
        ROOT / "scripts/rua_dynamics/appearance.py",
        *(ROOT / "src/gpt_g1").glob("*.py"),
    ]
    return {
        **rua_runs.source(),
        **sources(),
        **{str(p.relative_to(ROOT)): fingerprint(p) for p in extra},
    }


def manifest(release, mode, split):
    cfg = dict(
        profile=profile(release),
        release=release,
        check_roles=mode == "verify",
        memory="delta",
        syntax="brief",
        paused=False,
    )
    version = dict(
        config=cfg,
        server=spec(release),
        sources=files(),
        arm=mode,
        hz=HZ,
        horizon=HORIZON,
        start=START,
        requests=MAX_REQUESTS,
        max_age_ms=MAX_AGE_MS,
        held_tool=True,
        preface="none",
        packages={
            p: packages.version(p)
            for p in ("mujoco", "opencv-python", "Pillow", "numpy")
        },
    )
    return dict(
        split=split,
        seed=SEEDS[split],
        version=version,
        cases=[c.describe() for c in cases(split)],
    )


def register(path, split):
    if split == "dev":
        raise ValueError("A development panel cannot be registered")
    keys = {}
    for release in PROFILES:
        for mode in MODES:
            data = manifest(release, mode, split)
            keys[release + "-" + mode] = dict(digest=digest(data), n=len(data["cases"]))
    write(
        path,
        dict(
            when=datetime.now(timezone.utc).isoformat(),
            split=split,
            groups=keys,
            protocol="Same task family, all first attempts, three English and three Chinese layouts. Seven possible futures each. No motion on a missing replacement. One guarded correction at most, then fail closed. Report commanded and executed errors separately, including accepted false confirmations.",
        ),
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--split", choices=SEEDS, default="dev")
    ap.add_argument("--release", choices=PROFILES)
    ap.add_argument("--mode", choices=MODES)
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--register", action="store_true")
    for k in ("out", "server", "prior", "lock"):
        ap.add_argument("--" + k, type=Path, required=k == "out")
    a = ap.parse_args()
    if a.register:
        register(a.out, a.split)
        return
    if not (a.release and a.mode and a.server):
        ap.error("Specify release, mode and server")
    m = manifest(a.release, a.mode, a.split)
    v = m["version"]
    if a.split != "dev":
        if not (a.prior and a.lock):
            ap.error("Specify development batch and protocol")
        d = read(a.prior / "manifest.json")
        assert digest(d) == digest(manifest(a.release, a.mode, "dev"))
        for i, c in enumerate(d["cases"]):
            outcome(c, read(a.prior / f"{i:03}" / "record.json"), v)
        entry = read(a.lock)["groups"][a.release + "-" + a.mode]
        assert digest(m) == entry["digest"] and len(m["cases"]) == entry["n"]
    if verify(a.release, a.server) != v["server"]:
        raise ValueError("Checkpoint mismatch")
    start = rua_runs.begin(a.out, m, a.resume)
    for i, c in enumerate(cases(a.split)):
        if i < start:
            continue
        assert files() == v["sources"] and c.describe() == m["cases"][i]
        folder = a.out / f"{i:03}"
        folder.mkdir(exist_ok=True)
        ctrl = RevisionController(
            c.instruction, profile(a.release), guard=v["config"]["check_roles"]
        )
        r = play(c, ctrl, folder)
        row = outcome(c.describe(), r, v)
        print(
            i,
            c.name,
            row["passed"],
            row["status"],
            [(q["epoch"], q["pair"]) for q in r["requests"]],
            flush=True,
        )
    assert files() == v["sources"]


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Use Python without -O")
    main()
