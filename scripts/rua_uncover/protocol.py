"""Record and verify the exact controller, model, layout prefix and simulation."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_readback.protocol import (  # noqa: E402
    ROOT,
    build as parent,
    sources as original,
    digest,
    read,
)


def source_tree(folder):
    return {
        str(f.relative_to(ROOT)): sha256(f.read_bytes()).hexdigest()
        for f in sorted(folder.rglob("*"))
        if f.is_file() and f.suffix in (".py", ".yml", ".sh")
    }


def sources():
    return original() | source_tree(HERE)


def build(a):
    if (a.bench / "XPolicyLab/policy/AgentUncover").resolve() != HERE / "AgentUncover":
        raise ValueError("Incorrect policy path")
    plan = parent(a)
    plan["sources"].update(sources())
    plan.update(
        schema="rua-uncover-1",
        adapter="AgentUncover",
        control_change=(
            "Keep the layout proposal and independent readback. After one measured "
            "contact and sufficient vertical withdrawal, reidentify the full control "
            "from outside the work area. If the overview was inconclusive, require "
            "wrist exposure and a restored rim after retreat. Never repeat a stroke."
        ),
    )
    return plan


def register(builder):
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
    plan = builder(a)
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
    register(build)
