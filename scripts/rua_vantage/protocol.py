"""Pin the visible-measurement policy before starting a simulator run."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_dojo.protocol import declaration, digest, read, ROOT  # noqa: E402


def sources():
    deps = [
        *HERE.rglob("*.py"),
        HERE / "AgentVantage/deploy.yml",
        HERE / "AgentVantage/eval.sh",
        HERE.parent / "rua_parallax/grip.py",
        HERE.parent / "rua_parallax/optics.py",
    ]
    return {
        str(f.relative_to(ROOT)): sha256(f.read_bytes()).hexdigest()
        for f in sorted(deps)
    }


def build(a):
    if (a.bench / "XPolicyLab/policy/AgentVantage").resolve() != HERE / "AgentVantage":
        raise ValueError("Incorrect policy path")
    a.feedback = True
    plan = declaration(a)
    plan["sources"].update(sources())
    plan.update(
        schema="rua-vantage-1",
        adapter="AgentVantage",
        menu="Keep the original camera input, feedback menu, order, review and final criterion.",
        recovery="Only after a geometric refusal, test one view of the whole patch with a fresh wrist and support check or a direct route with a lower pickup height and the original tilt limit.",
        analysis="Report all registered layouts, including every refusal, native success, changed continuations, terminal claims, timings and interventions. These are development retests, not new tasks.",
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
