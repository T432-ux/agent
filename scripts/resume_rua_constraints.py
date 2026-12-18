"""Complete an interrupted same-image probe without replacing any recorded answer."""

import argparse
import json
import os
from pathlib import Path

from probe_rua_constraints import (
    CASES,
    HERE,
    baseline,
    digest,
    frames,
    import_module,
    live,
    mark,
    placement,
    protocol,
    checkpoint,
    run,
)


def resume(args):
    if not args.planner.isidentifier() or not __debug__:
        raise ValueError("Use a planner identifier and unoptimized interpreter")
    data = list(frames(args.source))
    registry = protocol(args.planner, data)
    assert (
        digest(registry) in (HERE.parent / "docs/agent-rua/stage6/PLAN.md").read_text()
    )
    assert digest(json.loads((args.report / "protocol.json").read_bytes())) == digest(
        registry
    )
    path = args.report / "answers.jsonl"
    lines = path.read_bytes()
    assert not lines or lines.endswith(b"\n")
    prefix = list(map(json.loads, lines.splitlines()))
    assert 0 <= len(prefix) < len(data) * len(CASES)
    model = Path(os.environ["RUA_SERVER"])
    checkpoint.verify("27b", model)
    assert live(model) == placement(18)
    planner = (
        baseline
        if args.planner == "upright"
        else import_module("rua_" + args.planner + ".planner").decide
    )
    for n, (i, rgb, board) in enumerate(data):
        for j, (words, route, mode) in enumerate(CASES):
            k = n * len(CASES) + j
            if k < len(prefix):
                row = prefix[k]
                assert (row["view"], row["case"]) == (i, j)
                old, log = planner(rgb, board, words, "27b", log=row["replies"])
                assert log == row["replies"] and row["program"] == (
                    old.receipt() if old else None
                )
                assert row["result"] == mark(route, mode, old)
                continue
            plan, log = planner(rgb, board, words, "27b")
            line = dict(
                view=i,
                case=j,
                replies=log,
                program=plan.receipt() if plan else None,
                result=mark(route, mode, plan),
            )
            with path.open("a") as out:
                print(json.dumps(line, ensure_ascii=False, allow_nan=False), file=out)
            print(i, j, line["result"], flush=True)
    assert path.read_bytes().startswith(lines)
    args.register = args.generate = False
    run(args)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source", required=True, type=Path)
    p.add_argument("--report", required=True, type=Path)
    p.add_argument("--planner", required=True)
    resume(p.parse_args())
