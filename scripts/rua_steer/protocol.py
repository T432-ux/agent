"""Pin the visible-measurement policy before starting a simulator run."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_span.protocol import build as parent, sources as original, digest, read, ROOT  # noqa: E402


def sources():
    deps = [
        *HERE.rglob("*.py"),
        HERE / "AgentSteer/deploy.yml",
        HERE / "AgentSteer/eval.sh",
        *(HERE.parent / "rua_oblique").glob("*.py"),
        HERE.parent / "rua_slide/geometry.py",
        HERE.parent / "rua_slide/plan.py",
    ]
    return original() | {
        str(f.relative_to(ROOT)): sha256(f.read_bytes()).hexdigest()
        for f in sorted(deps)
    }


def build(a):
    if (a.bench / "XPolicyLab/policy/AgentSteer").resolve() != HERE / "AgentSteer":
        raise ValueError("Incorrect policy path")
    plan = parent(a)
    plan["sources"].update(sources())
    plan.update(
        schema="rua-steer-1",
        adapter="AgentSteer",
        control_change="Look for two separated, coplanar supports on opposing sides. Use connected turning paths with a fixed finger gap until withdrawal, then remeasure from the head camera. Check small cross-axis errors separately. The model menu remains unchanged.",
        menu="Let the model choose viewing for a lateral slide, the grasp menu, or decline. After clearing the view require one matching footprint before contact. No task ID, layout, reward, segmentation or estimated pose from the evaluator.",
        analysis="Report layout IDs separately by exposure before this transfer. Keep inherited failures. Final native success owns the score. Count local confirmations and progress separately. No score used by policy.",
    )
    return plan


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("bench", "assets", "policy-python", "sim-python", "out"):
        p.add_argument("--" + name, type=Path, required=True)
    for name in ("task", "model"):
        p.add_argument("--" + name, required=True)
    for name in ("count", "earlier", "seed"):
        p.add_argument("--" + name, type=int, required=True)
    p.add_argument("--verify", action="store_true")
    p.add_argument("--compat6", action="store_true")
    a = p.parse_args()
    plan = build(a)
    if a.verify:
        if read(a.out)["protocol"] != plan:
            raise ValueError("Changed study")
    else:
        with a.out.open("x") as f:
            json.dump(
                dict(when=datetime.now(timezone.utc).isoformat(), protocol=plan),
                f,
                indent=2,
            )
            f.write("\n")
    print(plan["adapter"], a.task, a.count, digest(plan))


if __name__ == "__main__":
    main()
