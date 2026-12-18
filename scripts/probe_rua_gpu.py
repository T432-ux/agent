"""Compare the same signed questions with no CPU block override on this 5090."""

import argparse
from collections import Counter
from hashlib import sha256
from importlib import import_module
import json
import os
from pathlib import Path
from statistics import median

from probe_rua_constraints import HERE, frames, checkpoint, digest, protocol
from probe_rua_horizon import items
from rua_intent_checks.cases import mark
from rua_resident.setting import check, setting
from rua_uncover.protocol import source_tree


def run(args):
    data = [next(frames(args.source))]
    i, rgb, board = data[0]
    cases = items()
    plan = protocol(args.planner, data)
    for module in ("rua_facts", "rua_pact", "rua_stage6", "rua_resident"):
        plan["sources"].update(source_tree(HERE / module))
    plan["sources"]["scripts/" + Path(__file__).name] = sha256(
        Path(__file__).read_bytes()
    ).hexdigest()
    plan["sources"]["scripts/probe_rua_horizon.py"] = sha256(
        (HERE / "probe_rua_horizon.py").read_bytes()
    ).hexdigest()
    plan.update(cases=cases, probe="terminal-gpu-1", placement=setting())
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
        memory = check(server)
        assert memory["setting"] == plan["placement"]
        print("memory", memory, flush=True)
        root.mkdir(exist_ok=False)
        (root / "study.json").write_text(json.dumps(memory) + "\n")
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
    stats = json.loads((root / "study.json").read_text())
    assert stats["setting"] == setting() and stats["service_mib"] > 16000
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
