"""Evaluate a visible rim on LIBERO-Spatial. Only official initial states and env.step."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import json
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [
    str(ROOT / k)
    for k in (
        "src",
        "scripts",
        "scripts/rua_compact",
        "scripts/rua_stream",
        "scripts/rua_transfer",
    )
]
import cv2  # noqa: E402
import numpy as np  # noqa: E402
import rua_runs  # noqa: E402
from rua_revision import checkpoint  # noqa: E402
import study  # noqa: E402
from cycle import play  # noqa: E402
from lab import Table  # noqa: E402
from simulator import CAMERA, WRIST, Episode, MAX_STEPS, SIZE, task_input, save  # noqa: E402

MODES = ("image", "metric")


class Recorder(Table):
    """Keep the original single-transfer action budget and defer archiving."""

    advance = Episode.advance


@contextmanager
def trial(folder, requested):
    from libero.libero.envs import OffScreenRenderEnv

    identity, bddl, initial = task_input(
        requested["suite"], requested["index"], requested["state"]
    )
    if identity != requested:
        raise ValueError("Benchmark inputs changed")
    np.random.seed(0)
    env = OffScreenRenderEnv(
        bddl_file_name=bddl,
        camera_names=[CAMERA, WRIST],
        camera_heights=SIZE,
        camera_widths=SIZE,
        camera_depths=True,
        control_freq=20,
        horizon=MAX_STEPS,
        ignore_done=True,
    )
    try:
        env.seed(0)
        env.reset()
        episode = Recorder(env, env.set_init_state(initial), folder, identity)
        try:
            yield episode
        finally:
            episode.write()
    finally:
        env.close()


def sources():
    extra = [*sorted(HERE.glob("*.py")), Path(checkpoint.__file__).resolve()]
    return study.sources() | {
        str(f.relative_to(ROOT)): sha256(f.read_bytes()).hexdigest() for f in extra
    }


def version(model, mode):
    profile = checkpoint.profile(model)
    original = study.version(profile, mode)
    return dict(
        profile=profile,
        release=model,
        server=checkpoint.spec(model),
        mode=mode,
        versions=original["versions"],
        libero=original["libero"],
        sources=sources(),
        size=SIZE,
        settle=original["settle"],
        horizon=MAX_STEPS,
        hz=20,
        max_tokens=6,
    )


def panels():
    yield "dev", [0]
    yield "new", [1, 2, 3, 4]
    for i in range(5, 50, 5):
        yield f"more-{i:02d}", list(range(i, i + 5))


def manifest(model, mode, split):
    states = dict(panels())[split]
    return dict(
        split=split,
        version=version(model, mode),
        tasks=[
            task_input("libero_spatial", i, k)[0] for k in states for i in range(10)
        ],
    )


def register(out, models, modes, splits):
    groups = {
        f"{p}-{v}-{s}": study.digest(manifest(p, v, s))
        for p in models
        for v in modes
        for s in splits
    }
    rua_runs.store(
        out,
        dict(
            when=datetime.now(timezone.utc).isoformat(),
            groups=groups,
            protocol="All ten spatial tasks per initial state. State zero used for geometry and development. New panel states one through four, remaining grid five through forty-nine. One semantic call. Image includes marked RGB. Metric also includes measured dimensions. Same rim pinch and visual check. Score official final predicate, sustained last ten steps, first hit through step 230, and complete independent transfer. Report non-goal object motions and verification errors even when native success is true. Never pool the development panel into fresh performance.",
        ),
    )


def check_prior(folder, model, mode):
    old = manifest(model, mode, "dev")
    if old != json.loads((folder / "manifest.json").read_bytes()) or not all(
        (folder / f"{i:03d}" / (part + ".json")).is_file()
        for i in range(10)
        for part in ("public", "trace", "judge")
    ):
        raise ValueError("Earlier evidence incomplete or changed")


def run(a):
    model = a.model
    mode = a.mode
    splits = (
        [s for s, _ in panels() if s.startswith("more-")]
        if a.split == "more"
        else [a.split]
    )
    if a.split != "dev":
        if not a.lock or not a.prior:
            raise ValueError(
                "Preregister this panel and check its earlier development run"
            )
        check_prior(a.prior, model, mode)
        lock = json.loads(a.lock.read_bytes())
    if not a.server or checkpoint.verify(model, a.server) != checkpoint.spec(model):
        raise ValueError("Unverified deployment")
    new = False
    for split in splits:
        m = manifest(model, mode, split)
        if split != "dev" and lock["groups"][f"{model}-{mode}-{split}"] != study.digest(
            m
        ):
            raise ValueError("Registration mismatch")
        root = (
            a.out if a.split != "more" else a.out / (mode + "-" + split + "-" + model)
        )
        exists = root.exists()
        if exists and (new or not a.resume):
            raise FileExistsError(str(root))
        if exists and all(
            (root / f"{i:03d}" / (name + ".json")).is_file()
            for i in range(len(m["tasks"]))
            for name in ("public", "trace", "judge")
        ):
            if m != json.loads((root / "manifest.json").read_bytes()):
                raise ValueError("Previous panel changed")
            continue
        new = True
        start = rua_runs.begin(root, m, exists)
        for i, task in enumerate(m["tasks"]):
            if i < start:
                continue
            if sources() != m["version"]["sources"]:
                raise ValueError("Controller changed mid-run")
            d = root / f"{i:03}"
            d.mkdir()
            with trial(d, task) as env:
                r = play(
                    task["language"],
                    m["version"]["profile"],
                    mode,
                    env.state,
                    env.photo,
                    env.advance,
                )
                save(d / "public.json", r)
            q = [u["text"] for u in r["requests"]]
            print(
                split,
                i,
                task["index"],
                task["state"],
                q,
                r["status"],
                r["reason"],
                len(env.trace),
                env.privileged[-1]["native"],
                flush=True,
            )
        if sources() != m["version"]["sources"]:
            raise ValueError("Changed controller")
    if not new:
        raise ValueError("All episodes already complete")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--register", nargs="+", choices=checkpoint.PROFILES)
    ap.add_argument("--model", choices=checkpoint.PROFILES)
    ap.add_argument("--mode", choices=MODES)
    ap.add_argument("--split", choices=("dev", "new", "more"), default="new")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--prior", type=Path)
    ap.add_argument("--lock", type=Path)
    ap.add_argument("--server", type=Path)
    ap.add_argument("--resume", action="store_true")
    a = ap.parse_args()
    cv2.setNumThreads(1)
    if a.register:
        if a.split == "dev":
            ap.error("Cannot register development cases")
        splits = (
            [s for s, _ in panels() if s.startswith("more-")]
            if a.split == "more"
            else ["new"]
        )
        register(a.out, a.register, [a.mode] if a.mode else MODES, splits)
        return
    if not a.model or not a.mode:
        ap.error("Choose a model and mode")
    run(a)


if __name__ == "__main__":
    main()
