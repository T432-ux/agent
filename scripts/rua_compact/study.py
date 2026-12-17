"""Paired local evaluation of compact actions and roll-forward visual checks on official states."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import importlib.metadata as packages
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [
    str(ROOT / p)
    for p in ("src", "scripts", "scripts/rua_transfer", "scripts/rua_stream")
]
import rua_runs  # noqa: E402
from choose import MODES  # noqa: E402
from execute import execute  # noqa: E402
from lab import trial, BUDGET  # noqa: E402
from run import revision  # noqa: E402
from serve_models import PROFILES, spec, verify  # noqa: E402
from simulator import SETTLE, SIZE, save, task_input  # noqa: E402

SPLITS = ("dev", "objects", "calibration", "paired", "novel", "followup")
DOUBLE = (0, 1, 7)


def schedule(split):
    def single(states):
        return [
            ("libero_object", index, state) for state in states for index in range(10)
        ]

    def double(states):
        return [("libero_10", index, state) for state in states for index in DOUBLE]

    if split == "dev":
        return [("libero_90", i, 0) for i in (46, 47, 51, 52)] + double([0])
    if split == "objects":
        return single([0])
    if split == "calibration":
        return single([1, 2, 3])
    if split == "paired":
        return single([4, 5, 6])
    if split == "novel":
        return single([7, 8, 9]) + double([1, 2, 3])
    if split == "followup":
        return single([10, 11, 12]) + double([4, 5, 6])
    raise ValueError(split)


def digest(value):
    return sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def sources():
    files = [HERE / (p + ".py") for p in ("choose", "execute", "study", "lab")]
    files += [
        ROOT / "scripts/rua_transfer" / (p + ".py")
        for p in ("run", "servo", "sensing", "simulator", "serve_models", "inventory")
    ]
    files += [
        ROOT / "scripts/rua_stream/decide.py",
        ROOT / "scripts/rua_stage3/serve.py",
    ]
    files += list((ROOT / "src/gpt_g1").glob("*.py"))
    return rua_runs.source() | {
        str(f.relative_to(ROOT)): sha256(f.read_bytes()).hexdigest()
        for f in sorted(files)
    }


def version(profile, mode):
    return dict(
        profile=profile,
        server=spec(profile),
        libero=revision(),
        sources=sources(),
        mode=mode,
        horizon=BUDGET,
        settle=SETTLE,
        size=SIZE,
        during_inference_hz=20,
        max_tokens=24,
        palm_offset=True,
        wrist_if_hidden=True,
        deferred_archive=True,
        explicit_both=True,
        versions={
            p: packages.version(p)
            for p in (
                "torch",
                "numpy",
                "scipy",
                "mujoco",
                "robosuite",
                "opencv-python",
                "Pillow",
            )
        },
    )


def manifest(profile, mode, split):
    return dict(
        version=version(profile, mode),
        split=split,
        tasks=[task_input(*x)[0] for x in schedule(split)],
    )


def register(path, split):
    if split not in ("novel", "followup"):
        raise ValueError("Use a new panel for this registration")
    groups = {}
    for profile in PROFILES:
        for mode in MODES:
            m = manifest(profile, mode, split)
            groups[profile + "-" + mode] = dict(digest=digest(m), n=len(m["tasks"]))
    with path.open("x", encoding="utf8") as f:
        json.dump(
            dict(
                when=datetime.now(timezone.utc).isoformat(),
                split=split,
                schedule=schedule(split),
                groups=groups,
                protocol="Every state once per arm. Include inference idle steps, 300 single or 520 double control steps. Score native final, last 10, complete sequence and public confirmation. Report any non-goal movement >15 mm and false confirmation. Do not pool one- and two-transfer tasks.",
            ),
            f,
            indent=2,
        )
        f.write("\n")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--model", choices=PROFILES)
    ap.add_argument("--mode", choices=MODES)
    ap.add_argument("--split", choices=SPLITS, required=True)
    ap.add_argument("--server", type=Path)
    ap.add_argument("--freeze-from", type=Path)
    ap.add_argument("--lock", type=Path)
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--register", action="store_true")
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    if a.register:
        register(a.out, a.split)
        return
    if not (a.model and a.mode and a.server):
        ap.error("Specify --model, --mode and --server")
    if a.split != "dev" and not a.freeze_from:
        ap.error("Specify --freeze-from for a subsequent run")
    if a.split in ("novel", "followup") and not a.lock:
        ap.error("Specify the pre-registered panel --lock")
    m = manifest(a.model, a.mode, a.split)
    if a.lock:
        lock = json.loads(a.lock.read_bytes())
        if lock["groups"][a.model + "-" + a.mode]["digest"] != digest(m):
            raise ValueError("Protocol differs from registration")
    if a.freeze_from:
        prior = json.loads((a.freeze_from / "manifest.json").read_bytes())
        if (
            prior["split"] != "dev"
            or prior["version"] != m["version"]
            or not all(
                (a.freeze_from / f"{i:03}" / "public.json").exists()
                for i in range(len(prior["tasks"]))
            )
        ):
            raise ValueError("Complete development run with the same runtime required")
    if verify(a.model, a.server) != m["version"]["server"]:
        raise ValueError("Unexpected server")
    start = rua_runs.begin(a.out, m, a.resume)
    for i, identity in enumerate(m["tasks"]):
        if i < start:
            continue
        if sources() != m["version"]["sources"]:
            raise RuntimeError("Source drift")
        folder = a.out / f"{i:03}"
        folder.mkdir()
        with trial(folder, identity) as e:
            data = execute(
                identity["language"], a.model, a.mode, e.state, e.photo, e.advance
            )
            save(folder / "public.json", data)
        print(
            i,
            identity["suite"],
            identity["index"],
            identity["state"],
            data["choice"],
            data["status"],
            data["reason"],
            len(e.trace),
            len(data["holds"]),
            e.privileged[-1]["native"],
            flush=True,
        )
    if sources() != m["version"]["sources"]:
        raise RuntimeError("Source drift")


if __name__ == "__main__":
    main()
