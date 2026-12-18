"""Same-view counterfactuals. Only the perception result and words reach the policy."""

import argparse
from collections import Counter
from hashlib import sha256
from importlib import import_module
import json
import os
from pathlib import Path
from statistics import median
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [
    str(v)
    for v in (HERE, HERE / "rua_transfer", HERE / "rua_stream", HERE.parent / "src")
]
from rua_anchor.binding import decode  # noqa: E402
from rua_button_veto import panel  # noqa: E402
from rua_button_veto.permission import restriction  # noqa: E402
from rua_dojo.protocol import digest  # noqa: E402
from rua_intent_checks.cases import CASES, VIEWS, mark  # noqa: E402
from rua_kit_cache.placement import live, placement  # noqa: E402
from rua_options import menu  # noqa: E402
from rua_revision import checkpoint  # noqa: E402
from rua_turns.review import fingerprint  # noqa: E402
from rua_upright.protocol import sources  # noqa: E402
from rua_uncover.protocol import source_tree  # noqa: E402


def baseline(rgb, board, words, model, log=None):
    if restriction(words) == "decline":
        return None, {}
    replies = {}
    proposal = (
        panel.propose(rgb, board, words, model) if log is None else log["proposal"]
    )
    body, pic = panel.goal_packet(rgb, board, words, model)
    assert proposal["image_sha256"] == pic
    assert proposal["request_sha256"] == fingerprint(body)
    assert 0 < proposal["output_tokens"] <= body["max_tokens"]
    assert proposal["sent"] <= proposal["first"] <= proposal["end"]
    assert proposal["text"] == menu.convert(
        panel.view(board, words), proposal["choice"], inverse=False
    )
    replies["proposal"] = proposal
    if proposal["text"] == "STOP":
        return None, replies
    first = decode(board, proposal["text"])
    other = (
        panel.review(rgb, board, first, words, model) if log is None else log["review"]
    )
    replies["review"] = other
    assert proposal["end"] <= other["sent"]
    plan = panel.check(rgb, board, first, words, model, other)
    return plan, replies


def frames(folder):
    import cv2
    import numpy as np
    from rua_layout.board import perceive

    cv2.setNumThreads(1)
    for index in VIEWS:
        frame = folder / f"{index:03d}" / "rgb-0028.npz"
        with np.load(frame, allow_pickle=False) as npz:
            rgb = npz["cam_head"]
        board = perceive(rgb)
        assert (
            len(board.pads) == 3
            and len(board.pieces) == 2
            and set(board.switches) == {"J"}
        )
        assert board.state[0] < board.state[1]
        yield index, rgb, board


def protocol(key, inputs):
    code = sources() | source_tree(HERE / "rua_intent_checks")
    if key != "upright":
        code.update(source_tree(HERE / ("rua_" + key)))
    code[str(Path(__file__).resolve().relative_to(HERE.parent))] = sha256(
        Path(__file__).read_bytes()
    ).hexdigest()
    return dict(
        model=checkpoint.spec("27b"),
        placement=placement(18),
        sources=code,
        planner=key,
        inputs=[
            dict(view=i, image=sha256(rgb.tobytes()).hexdigest(), measured=b.dump())
            for i, rgb, b in inputs
        ],
        cases=CASES,
    )


def run(a):
    planner = (
        baseline
        if a.planner == "upright"
        else import_module("rua_" + a.planner + ".planner").decide
    )
    data = list(frames(a.source))
    registry = protocol(a.planner, data)
    stamp = digest(registry)
    print("Registration", stamp, flush=True)
    if a.register:
        return
    record = a.report / "answers.jsonl"
    config = a.report / "protocol.json"
    if a.generate:
        if stamp not in (HERE.parent / "docs/agent-rua/stage6/PLAN.md").read_text():
            raise ValueError("Register before generation")
        meta = Path(os.environ["RUA_SERVER"])
        checkpoint.verify("27b", meta)
        assert live(meta) == registry["placement"]
        a.report.mkdir(parents=True, exist_ok=False)
        config.write_text(
            json.dumps(registry, ensure_ascii=False, allow_nan=False) + "\n"
        )
        with record.open("x") as out:
            for i, rgb, board in data:
                for j, (words, route, mode) in enumerate(CASES):
                    plan, log = planner(rgb, board, words, "27b")
                    line = dict(
                        view=i,
                        case=j,
                        replies=log,
                        program=plan.receipt() if plan else None,
                        result=mark(route, mode, plan),
                    )
                    print(
                        json.dumps(line, ensure_ascii=False, allow_nan=False),
                        file=out,
                        flush=True,
                    )
                    print(i, j, line["result"], flush=True)
    assert digest(json.loads(config.read_bytes())) == stamp
    rows = list(map(json.loads, record.read_text().splitlines()))
    assert len(rows) == len(data) * len(CASES)
    counts = Counter()
    latencies = []
    last = 0
    for batch, (i, rgb, board) in enumerate(data):
        for j, (words, route, mode) in enumerate(CASES):
            line = rows[batch * len(CASES) + j]
            assert (line["view"], line["case"]) == (i, j)
            plan, log = planner(rgb, board, words, "27b", log=line["replies"])
            assert log == line["replies"] and line["program"] == (
                plan.receipt() if plan else None
            )
            assert mark(route, mode, plan) == line["result"]
            counts[line["result"]] += 1
            if log:
                assert last <= min(r["sent"] for r in log.values())
                last = max(r["end"] for r in log.values())
                if route != "reject":
                    latencies.append(
                        (last - min(r["sent"] for r in log.values())) / 1e6
                    )
    print("Verified", stamp, sha256(record.read_bytes()).hexdigest(), dict(counts))
    if latencies:
        print(
            "Operation decision time, including stopped attempts with calls",
            len(latencies),
            round(median(latencies), 3),
            "ms",
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--report", type=Path, required=True)
    p.add_argument("--planner", required=True, type=str)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--generate", action="store_true")
    mode.add_argument("--register", action="store_true")
    args = p.parse_args()
    if not args.planner.isidentifier() or not __debug__:
        raise SystemExit("Use an unoptimized interpreter and a planner identifier")
    run(args)
