"""Pin the visible-measurement policy before starting a simulator run."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_pulse.protocol import build as parent, sources as original, digest, read, ROOT  # noqa: E402


from rua_dojo.protocol import files  # noqa: E402


def sources():
    deps = [
        *HERE.rglob("*.py"),
        HERE / "AgentPanel/deploy.yml",
        HERE / "AgentPanel/eval.sh",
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
    if (a.bench / "XPolicyLab/policy/AgentPanel").resolve() != HERE / "AgentPanel":
        raise ValueError("Incorrect policy path")
    plan = parent(a)
    plan["sources"].update(sources())
    plan.update(
        schema="rua-panel-1",
        adapter="AgentPanel",
        control_change="Route the public overview and words into a single checked menu. Reuse feedback grasping, outline-guided turns with remeasurement, and bounded presses with release observations. A lift cannot be substituted for a stack or any multi-action request.",
        menu="H hold, S stack, P slide, K keys, X decline. Read only the head RGB and complete instruction to select the capability. Further close-up choices use the original frame. No task metadata or native checks.",
        analysis="Report every attempted trial including unsupported requests, original scores, tool selection, timing, actual motion, recovery and false claims. Separate previously seen scenes from new layouts.",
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
