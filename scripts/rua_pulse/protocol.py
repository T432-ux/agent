"""Pin the visible-measurement policy before starting a simulator run."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_tap.protocol import build as parent, sources as original, digest, read, ROOT  # noqa: E402


def sources():
    deps = [
        *HERE.rglob("*.py"),
        HERE / "AgentPulse/deploy.yml",
        HERE / "AgentPulse/eval.sh",
    ]
    return original() | {
        str(f.relative_to(ROOT)): sha256(f.read_bytes()).hexdigest()
        for f in sorted(deps)
    }


def build(a):
    if (a.bench / "XPolicyLab/policy/AgentPulse").resolve() != HERE / "AgentPulse":
        raise ValueError("Incorrect policy path")
    plan = parent(a)
    plan["sources"].update(sources())
    plan.update(
        schema="rua-pulse-1",
        adapter="AgentPulse",
        control_change="Screen tool coverage against the full instruction without the UI. Approach slowly, reduce load on resistance and limit the next descent using this key’s earlier measured height. Require visible recovery and a changed fingertip height before the next press.",
        menu="Select from local control keys, the existing stack, hold and slide menu, and abstention. Review proposed tool coverage against the original words before dispatch. No supplied order, task ID, card value, object state, simulator contacts or reward.",
        analysis="Grade only from the native scorer. Report entered programs, displacements, contact indicators, return to rest and any premature completion separately. A full mechanical stroke alone does not verify the requested counts.",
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
