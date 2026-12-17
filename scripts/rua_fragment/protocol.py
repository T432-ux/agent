"""Keep a versioned three-frame comparison separate from the original runs."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_rebind.protocol import (  # noqa: E402
    build as baseline,
    sources as original,
    PROMPTS,
    PROFILES,
    ROOT,
    read,
    digest,
)


def sources():
    paths = [
        *HERE.rglob("*.py"),
        HERE / "AgentTrack/deploy.yml",
        HERE / "AgentTrack/eval.sh",
    ]
    return original() | {
        str(f.relative_to(ROOT)): sha256(f.read_bytes()).hexdigest()
        for f in sorted(paths)
    }


def build(a):
    if (a.bench / "XPolicyLab/policy/AgentTrack").resolve() != HERE / "AgentTrack":
        raise ValueError("Incorrect adapter path")
    spec = baseline(a)
    spec.update(schema="rua-fragment-1", adapter="AgentTrack", sources=sources())
    spec["outcome"] += (
        " Only for a clipped middle region, require two measurements of the full body, containment in both, a unique hue, and stable anchors. Check the full command on fresh measurements."
    )
    return spec


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for k in ("bench", "assets", "policy-python", "sim-python", "out"):
        p.add_argument("--" + k, required=True, type=Path)
    p.add_argument("--model", required=True, choices=PROFILES)
    p.add_argument("--dialogue", required=True, choices=PROMPTS)
    p.add_argument("--display", required=True, choices=("names", "tiles"))
    p.add_argument("--reaction", required=True, choices=("overlap",))
    for k in ("count", "earlier", "seed"):
        p.add_argument("--" + k, required=True, type=int)
    p.add_argument("--verify", action="store_true")
    a = p.parse_args()
    spec = build(a)
    if a.verify:
        if read(a.out)["protocol"] != spec:
            raise ValueError("Changed three-frame experiment")
    else:
        with a.out.open("x") as f:
            json.dump(
                dict(when=datetime.now(timezone.utc).isoformat(), protocol=spec),
                f,
                indent=2,
            )
            f.write("\n")
    print(a.model, a.dialogue, a.count, digest(spec))


if __name__ == "__main__":
    main()
