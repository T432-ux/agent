"""Lock all input, control and scoring code before any evaluation query."""

from hashlib import sha256
import json
import platform
from pathlib import Path

import cv2
import mujoco
import numpy
import PIL

from rua_runs import line
from .cases import generate, BATCHES
from .episode import WAIT, LIMIT, TAIL

ROOT = Path(__file__).resolve().parents[2]
HERE = ROOT / "docs/agent-rua/relative"
LOCK = (
    "cases",
    "rig",
    "motion",
    "plan",
    "driver",
    "language",
    "form",
    "episode",
    "judge",
    "local",
    "protocol",
    "pairs",
)
MODES = ("project", "live")


def read(file):
    return json.loads(file.read_bytes())


def digest(value):
    return sha256(line(value)).hexdigest()


def sources():
    paths = (
        [f"scripts/rua_relative/{name}.py" for name in LOCK]
        + [
            f"scripts/rua_stream/{name}.py"
            for name in ("world", "control", "decide", "observe")
        ]
        + [
            "scripts/rua_runs.py",
            "scripts/run_rua_relative.py",
            "scripts/rua_focus/reader.py",
            "scripts/rua_transfer/serve_models.py",
            "scripts/rua_revision/checkpoint.py",
            "src/gpt_g1/g1_perception.py",
        ]
    )
    return {name: sha256((ROOT / name).read_bytes()).hexdigest() for name in paths}


def design():
    from .local import reader

    return dict(
        files=sources(),
        seeds=BATCHES,
        steps=dict(horizon=LIMIT, wait=WAIT, tail=TAIL),
        layouts={k: digest([c.dump() for c in generate(k)]) for k in BATCHES},
        simulation=dict(
            python=platform.python_version(),
            mujoco=mujoco.__version__,
            cv2=cv2.__version__,
            numpy=numpy.__version__,
            pil=PIL.__version__,
        ),
        servers={m: reader.version(m) for m in ("4b", "27b")},
        modes=MODES,
        style="form",
        splits=list(BATCHES),
        development=["pilot", "dev"],
    )


def check(plan):
    if digest(plan["design"]) != digest(design()):
        raise ValueError("Changed cases, software, model, or sources")


def manifest(plan, model, split):
    if model not in plan["design"]["servers"] or split not in BATCHES:
        raise ValueError("Unregistered group")
    return dict(
        registration=digest(plan),
        model=model,
        split=split,
        cases=[c.dump() for c in generate(split)],
    )
