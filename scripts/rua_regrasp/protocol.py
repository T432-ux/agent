"""Predeclare each actuator intervention and recovery outside the policy server."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_regrasp.AgentRegrasp.stimulus import DELAY  # noqa:E402
from rua_dojo.protocol import ROOT, declaration, read, digest, files  # noqa:E402
from rua_revision.checkpoint import PROFILES  # noqa:E402


def sources():
    paths = [
        *HERE.rglob("*.py"),
        *(HERE.parent / "rua_parallax").glob("*.py"),
        HERE / "AgentRegrasp/deploy.yml",
        HERE / "AgentRegrasp/eval.sh",
    ]
    return files("AgentFeedback") | {
        str(f.relative_to(ROOT)): sha256(f.read_bytes()).hexdigest()
        for f in sorted(paths)
    }


def build(a):
    if (a.bench / "XPolicyLab/policy/AgentRegrasp").resolve() != HERE / "AgentRegrasp":
        raise ValueError("Wrong pinch intervention")
    a.compat6 = True
    a.task = "stack_blocks_by_language"
    a.feedback = True
    original = declaration(a)
    return original | dict(
        schema="rua-regrasp-1",
        adapter="AgentRegrasp",
        sources=sources(),
        pinch=a.pinch,
        recovery=a.recovery,
        delay=DELAY,
        outcome="Unmodified original criterion, single-environment simulated gripper intervention. Count all attempted layouts, missed close requests, first lift diagnosis, repeat descent, reacquisition, interruption, and complete task outcome. Never pool with unmodified tasks.",
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    for key in ("bench", "assets", "policy-python", "sim-python", "out"):
        ap.add_argument("--" + key, type=Path, required=True)
    ap.add_argument("--model", choices=PROFILES, required=True)
    ap.add_argument("--count", type=int, required=True)
    ap.add_argument("--earlier", type=int, required=True)
    ap.add_argument("--seed", type=int, required=True, choices=(0, 1, 2))
    ap.add_argument("--pinch", choices=("normal", "delay"), required=True)
    ap.add_argument("--recovery", choices=("watch", "retry"), required=True)
    ap.add_argument("--verify", action="store_true")
    a = ap.parse_args()
    if not __debug__:
        ap.error("Need normal Python assertions")
    p = build(a)
    if a.verify:
        if read(a.out)["protocol"] != p:
            raise ValueError("Changed pinch protocol")
    else:
        with a.out.open("x") as f:
            json.dump(
                dict(when=datetime.now(timezone.utc).isoformat(), protocol=p),
                f,
                indent=2,
            )
            f.write("\n")
    print(p["profile"], p["pinch"], p["recovery"], len(p["layouts"]), digest(p))


if __name__ == "__main__":
    main()
