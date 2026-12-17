"""Predeclare the frozen input and planning schedule for a revocable update."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_duplex.AgentDuplex.stimulus import PROMPTS, SWITCH  # noqa:E402
from rua_duplex.protocol import sources as original  # noqa:E402
from rua_dojo.protocol import ROOT, declaration, read, digest  # noqa:E402
from rua_revision.checkpoint import PROFILES  # noqa:E402


def sources():
    paths = [
        *HERE.rglob("*.py"),
        HERE.parent / "rua_reference_check.py",
        HERE / "AgentEdit/deploy.yml",
        HERE / "AgentEdit/eval.sh",
    ]
    return original() | {
        str(f.relative_to(ROOT)): sha256(f.read_bytes()).hexdigest()
        for f in sorted(paths)
    }


def build(a):
    if (a.bench / "XPolicyLab/policy/AgentEdit").resolve() != HERE / "AgentEdit":
        raise ValueError("Wrong dialogue intervention")
    a.compat6 = True
    a.task = "stack_blocks_by_language"
    a.feedback = True
    original = declaration(a)
    return original | dict(
        schema="rua-rebind-1",
        adapter="AgentEdit",
        sources=sources(),
        dialogue=a.dialogue,
        reaction=a.reaction,
        display=a.display,
        interrupt=SWITCH + 2,
        switch=SWITCH,
        outcome="Separate local experiment. Use the edit frame or recall a previously visible surface only when the remaining unique observations agree. One model decision, using measured colour names with or without matched image crops during withdrawal. Recheck positions and identities on the dispatch frame. Count all refusals and budget stops. During a second change, count stops, late replies and any action past the stop. Count native success, camera checks and stale actions separately.",
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    for key in ("bench", "assets", "policy-python", "sim-python", "out"):
        ap.add_argument("--" + key, type=Path, required=True)
    ap.add_argument("--model", choices=PROFILES, required=True)
    ap.add_argument("--count", type=int, required=True)
    ap.add_argument("--earlier", type=int, required=True)
    ap.add_argument("--seed", type=int, required=True, choices=(0, 1, 2))
    ap.add_argument("--dialogue", choices=PROMPTS, required=True)
    ap.add_argument("--reaction", choices=("overlap",), required=True)
    ap.add_argument("--display", choices=("tiles", "names", "current"), required=True)
    ap.add_argument("--verify", action="store_true")
    a = ap.parse_args()
    if not __debug__:
        ap.error("Need normal Python assertions")
    p = build(a)
    if a.verify:
        if read(a.out)["protocol"] != p:
            raise ValueError("Changed dialogue protocol")
    else:
        with a.out.open("x") as f:
            json.dump(
                dict(when=datetime.now(timezone.utc).isoformat(), protocol=p),
                f,
                indent=2,
            )
            f.write("\n")
    print(
        p["profile"],
        p["dialogue"],
        p["reaction"],
        p["display"],
        len(p["layouts"]),
        digest(p),
    )


if __name__ == "__main__":
    main()
