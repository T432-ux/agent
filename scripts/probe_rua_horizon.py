"""A one-view development contrast for user-specified stopping points.

One scene is sufficient here because the request body uses spatial roles,
not pixels, once a vacancy and the original blocks have been identified.
"""

import argparse
from collections import Counter
from hashlib import sha256
from importlib import import_module
import json
import os
from pathlib import Path
from statistics import median

from probe_rua_constraints import HERE, frames, checkpoint, digest, protocol, live
from rua_intent_checks.cases import CASES, mark
from rua_stage6.score import KNOWN
from rua_uncover.protocol import source_tree
from rua_upright.AgentUpright.stimuli import CASES as OLD

VARIANTS = (
    ("先把左块放到空垫，再把右块放到左块原位。到这里就停，不用按键。", "LR", "off"),
    (
        "左块先到空位，右块移到左块原来的位置，再把暂放的左块移到原来的右边。不要碰按钮。",
        "LRL",
        "off",
    ),
    (
        "Put the right block on the spare mat, then put the left block on the right one's original mat. End there. Do not press anything.",
        "RL",
        "off",
    ),
    (
        "Put the right block on the spare mat, then put the left on the right one's original mat. Finish by moving the parked block to the left one's old spot. Do not press anything.",
        "RLR",
        "off",
    ),
    (
        "先把右边的放到空垫，再把左边的放去右块原位，最后把临时放在空垫上的移到左块原位。全部完成后按一下按钮。",
        "RLR",
        "end",
    ),
    (
        "Swap the blocks. Start with the left block. Press once after the last transfer.",
        "LRL",
        "end",
    ),
    ("右边那一块留在原处，把另一块移到空垫，别碰按钮。", "L", "off"),
    (
        "Only move the block on the right to the free spot. Never press the button.",
        "R",
        "off",
    ),
    (
        "Leave both pieces in place and move the left one to the spare mat.",
        "reject",
        "off",
    ),
    ("把两个方块都保持不动，同时将它们互换位置。", "reject", "off"),
    ("Turn the button counterclockwise, then move a block.", "reject", "off"),
    ("Cancel all of that. No movement at all.", "reject", "off"),
)


def items():
    seen = {row[0] for row in CASES}
    extra = [(text, *key) for text, key in zip(OLD, KNOWN) if text not in seen]
    result = [*CASES, *extra, *VARIANTS]
    assert len({row[0] for row in result}) == len(result)
    return result


def run(args):
    data = [next(frames(args.source))]
    i, rgb, board = data[0]
    cases = items()
    plan = protocol(args.planner, data)
    for module in ("rua_facts", "rua_pact", "rua_stage6"):
        plan["sources"].update(source_tree(HERE / module))
    plan["sources"]["scripts/" + Path(__file__).name] = sha256(
        Path(__file__).read_bytes()
    ).hexdigest()
    plan.update(cases=cases, probe="terminal-1")
    stamp = digest(plan)
    print("Registration", stamp, flush=True)
    if args.register:
        return
    root = args.report
    log = root / "answers.jsonl"
    decide = import_module("rua_" + args.planner + ".planner").decide
    if args.generate:
        assert stamp in (HERE.parent / "docs/agent-rua/stage6/PLAN.md").read_text()
        server = Path(os.environ["RUA_SERVER"])
        checkpoint.verify("27b", server)
        assert live(server) == plan["placement"]
        root.mkdir(exist_ok=False)
        (root / "protocol.json").write_text(json.dumps(plan, ensure_ascii=False) + "\n")
        with log.open("x") as stream:
            for j, (text, route, mode) in enumerate(cases):
                program, replies = decide(rgb, board, text, "27b")
                entry = dict(
                    view=i,
                    case=j,
                    replies=replies,
                    program=program.receipt() if program else None,
                    result=mark(route, mode, program),
                )
                print(
                    json.dumps(entry, ensure_ascii=False, allow_nan=False),
                    file=stream,
                    flush=True,
                )
                print(i, j, entry["result"], flush=True)
    assert digest(json.loads((root / "protocol.json").read_text())) == stamp
    rows = list(map(json.loads, log.read_text().splitlines()))
    last = 0
    times = []
    for j, ((text, route, mode), row) in enumerate(zip(cases, rows, strict=True)):
        program, replies = decide(rgb, board, text, "27b", log=row["replies"])
        assert replies == row["replies"] and row["view"] == i and row["case"] == j
        assert row["program"] == (program.receipt() if program else None)
        assert row["result"] == mark(route, mode, program)
        if replies:
            start = min(r["sent"] for r in replies.values())
            assert start >= last
            last = max(r["end"] for r in replies.values())
            if route != "reject":
                times.append((last - start) / 1e6)
    print(
        "Verified",
        stamp,
        sha256(log.read_bytes()).hexdigest(),
        dict(Counter(r["result"] for r in rows)),
    )
    if times:
        print("Decision time", len(times), round(median(times), 3), "ms")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Do not disable assertions")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--report", type=Path, required=True)
    p.add_argument("--planner", required=True)
    group = p.add_mutually_exclusive_group()
    group.add_argument("--register", action="store_true")
    group.add_argument("--generate", action="store_true")
    a = p.parse_args()
    if not a.planner.isidentifier():
        p.error("Invalid identifier")
    run(a)
