"""Clocked Mandarin speech and camera experiment with two interruption policies."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [
    str(ROOT / f)
    for f in (
        "src",
        "scripts",
        "scripts/rua_stream",
        "scripts/rua_transfer",
        "scripts/rua_console",
    )
]

import cv2  # noqa: E402
import rua_runs  # noqa: E402
from listener import recognizer  # noqa: E402
from channel import digest  # noqa: E402
from interaction import play, HORIZON  # noqa: E402
from scenes import schedule, SEEDS  # noqa: E402
from synth import renderer, ACK  # noqa: E402
from serve_models import verify, spec, PROFILES  # noqa: E402

MODES = ("endpoint", "barge")


def hash_data(data):
    return sha256(
        json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def sources():
    paths = list(HERE.glob("*.py")) + [
        ROOT / "scripts/rua_stream" / (k + ".py")
        for k in ("control", "decide", "runtime", "observe", "world")
    ]
    paths.extend(
        ROOT / f
        for f in [
            "scripts/rua_console/interlock.py",
            "scripts/rua_transfer/serve_models.py",
            "scripts/rua_stage3/serve.py",
            "src/gpt_g1/g1_perception.py",
        ]
    )
    return rua_runs.source() | {
        str(p.relative_to(ROOT)): sha256(p.read_bytes()).hexdigest()
        for p in sorted(paths)
    }


def manifest(split, profile, mode, synth):
    cases = list(schedule(split))
    for case in cases:
        case["clips"] = [
            digest(synth(case[k], case["voice"], case["speed"]))
            for k in ("first", "follow")
            if case[k]
        ]
    return dict(
        split=split,
        cases=cases,
        version=dict(
            mode=mode,
            profile=profile,
            server=spec(profile),
            sources=sources(),
            response=digest(synth(ACK)),
            hz=20,
            pcm_rate=16000,
            block_ms=20,
            horizon=HORIZON,
            packages={
                p: version(p)
                for p in (
                    "sherpa-onnx",
                    "sherpa-onnx-core",
                    "numpy",
                    "opencv-python",
                    "mujoco",
                    "Pillow",
                )
            },
        ),
    )


def read(path):
    return json.loads(path.read_bytes())


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--models", type=Path, required=True)
    ap.add_argument("--register", action="store_true")
    ap.add_argument("--split", choices=SEEDS, required=True)
    ap.add_argument("--mode", choices=MODES)
    ap.add_argument("--profile", choices=PROFILES)
    ap.add_argument("--server", type=Path)
    ap.add_argument("--prior", type=Path)
    ap.add_argument("--lock", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--resume", action="store_true")
    a = ap.parse_args()
    cv2.setNumThreads(1)
    synth = renderer(a.models)
    if a.register:
        rua_runs.store(
            a.out,
            dict(
                when=datetime.now(timezone.utc).isoformat(),
                split=a.split,
                groups={
                    f"{p}-{m}": hash_data(manifest(a.split, p, m, synth))
                    for p in PROFILES
                    for m in MODES
                },
                design=(
                    "Paired identical PCM streams, layouts and 20 Hz dynamics. The first voiced segment starts "
                    "the transfer. Inject the second segment in the approach or carry phase, overlapping "
                    "the simulated audio reply. Compare final-only and onset hold before final text. Never "
                    "submit partial hypotheses. Score stable transfers, early and loaded cancellation and "
                    "superseded motion separately. Retain missed and corrupted ASR. Report acoustic onset to "
                    "output hold, detected voice to output hold and endpoint to revised dispatch separately."
                ),
            ),
        )
        return
    if not (a.mode and a.profile and a.server):
        ap.error("Need a mode, profile and running local model")
    m = manifest(a.split, a.profile, a.mode, synth)
    if a.split != "dev":
        if not (a.prior and a.lock):
            ap.error("Need the matched development run and registration")
        prior = read(a.prior / "manifest.json")
        if (
            prior["split"] != "dev"
            or prior["version"] != m["version"]
            or not all(
                (a.prior / f"{i:03}" / "record.json").exists()
                for i in range(len(prior["cases"]))
            )
            or read(a.lock)["groups"][a.profile + "-" + a.mode] != hash_data(m)
        ):
            raise ValueError("Mismatched configuration")
    if verify(a.profile, a.server) != m["version"]["server"]:
        raise ValueError("Unexpected service")
    decoder = recognizer(a.models)
    start = rua_runs.begin(a.out, m, a.resume)
    for i, c in enumerate(m["cases"]):
        if i < start:
            continue
        if sources() != m["version"]["sources"]:
            raise ValueError("Source drift")
        folder = a.out / f"{i:03}"
        folder.mkdir()
        record = play(c, a.profile, a.mode, decoder, synth)
        rua_runs.store(folder / "record.json", record)
        print(
            i,
            c["name"],
            record["status"],
            len(record["ticks"]),
            [q["text"] for q in record["delivered"] if q["kind"] == "final"],
            [q["text"] for q in record["requests"]],
            flush=True,
        )
    if sources() != m["version"]["sources"]:
        raise ValueError("Source drift")


if __name__ == "__main__":
    main()
