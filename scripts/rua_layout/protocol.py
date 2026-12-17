"""Pin the visible-measurement policy before starting a simulator run."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_survey.protocol import (  # noqa: E402
    build as parent,
    sources as original,
    digest,
    read,
    ROOT,
)


from rua_dojo.protocol import files  # noqa: E402


def sources():
    deps = [
        *HERE.rglob("*.py"),
        HERE.parent / "rua_parallax/optics.py",
        HERE.parent / "rua_parallax/grip.py",
        HERE / "AgentLayout/deploy.yml",
        HERE / "AgentLayout/eval.sh",
    ]
    return (
        files("AgentFeedback")
        | original()
        | {
            str(f.relative_to(ROOT)): sha256(f.read_bytes()).hexdigest()
            for f in sorted(deps)
        }
    )


def build(a):
    if (a.bench / "XPolicyLab/policy/AgentLayout").resolve() != HERE / "AgentLayout":
        raise ValueError("Incorrect policy path")
    plan = parent(a)
    plan["sources"].update(sources())
    plan.update(
        schema="rua-layout-1",
        adapter="AgentLayout",
        control_change="Add general explicit destinations among measured pads. Plan transfers into visible vacancies, check actual occupancy before each optional press, and verify the full arrangement before returning to the measured home poses.",
        menu="H,S,P,K,G,X. Only G asks for a photo-based final assignment and an independent review against the request. Source ids survive a change of location. No task ids, pose truth or preset order.",
        analysis="Report physical trials, including non-decisions and local failures, separately from first-frame matching and previously recorded wrist checks. Separate new layouts, repeat trials and other controllers. Count native success only at the original scorer.",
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
