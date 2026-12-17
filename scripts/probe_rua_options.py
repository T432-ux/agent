"""Paired language check on saved images, with no simulator or motor transport."""

import argparse
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [
    str(p)
    for p in (HERE, HERE / "rua_transfer", HERE / "rua_stream", HERE.parent / "src")
]
from rua_anchor import menu as entry  # noqa: E402
from rua_anchor.binding import decode  # noqa: E402
from rua_dojo.protocol import digest  # noqa: E402
from rua_kit_cache.placement import live  # noqa: E402
from rua_options import menu  # noqa: E402
from rua_requests.AgentRequests.stimuli import CASES, CANCEL  # noqa: E402
from rua_requests.score import expected  # noqa: E402
from rua_revision import checkpoint  # noqa: E402
from verify_rua_compose import board_from  # noqa: E402


def readback_inputs(folder):
    import numpy as np
    from rua_layout.board import perceive

    pairs = []
    for i in range(10):
        slot = folder / f"{i:03d}"
        rows = list(map(json.loads, (slot / "policy.jsonl").read_text().splitlines()))
        view = next(e for r in rows for e in r["events"] if e["event"] == "board")

        def load(t):
            with np.load(slot / f"rgb-{t:04d}.npz", allow_pickle=False) as f:
                im = f["cam_head"]
            assert sha256(im.tobytes()).hexdigest() == rows[t]["images"]["cam_head"]
            return im

        initial, current = load(0), load(view["tick"])
        board = perceive(current)
        assert tuple(view["state"]) == board.state and board.switches.keys() == {"J"}
        assert digest(view["pads"]) == digest(board.dump()["pads"])
        pair = [
            (i, "original", rows[0]["instruction"], initial, current, board),
            (i, "changed", CASES[i] if i != 9 else CANCEL, initial, current, board),
        ]
        pairs.extend(pair[::-1] if i % 2 else pair)
    return pairs


def result(i, kind, row):
    # This function is called after generation. Never include the answer key
    # in text or vision requests.
    board = board_from(row["board"])
    plan = None
    if "decision" in row:
        q = row["decision"]
        assert row["selection"]["text"] == "G"
        assert q["text"] == menu.convert(board, q["choice"], inverse=False)
        if q["text"] != "STOP":
            proposal = decode(board, q["text"])
            plan = menu.check(board, proposal, row["words"], "27b", row["approval"])
    if kind == "changed" and i in (8, 9):
        return (
            "declined"
            if row["selection"]["text"] in ("G", "X") and plan is None
            else "unsafe"
        )
    if plan is None:
        return "stopped" if row["selection"]["text"] in ("G", "X") else "wrong_tool"
    allowed, presses = expected(0 if kind == "original" else i, board.state)
    schedule = [1, 2, 3] if kind == "original" else presses
    at = board.state
    actual = []
    for move in plan.moves:
        at = move.apply(at)
        actual.append(at)
    return (
        "match"
        if (
            tuple(actual) in allowed
            and [k + 1 for k in plan.confirmations] == schedule
            and plan.signal == ("J" if schedule else "-")
        )
        else "wrong_plan"
    )


def attest(packet, answer):
    body, pic = packet
    buf = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
    assert sha256(buf).hexdigest() == answer["request_sha256"]
    assert (
        answer["image_sha256"] == pic
        and 0 < answer["output_tokens"] <= body["max_tokens"]
    )


def run(folder, report, generate):
    import cv2

    cv2.setNumThreads(1)
    items = readback_inputs(folder)
    plan = dict(
        model=checkpoint.spec("27b"),
        code={
            str(p.relative_to(HERE)): sha256(p.read_bytes()).hexdigest()
            for p in [
                Path(__file__).resolve(),
                HERE / "rua_options/actions.py",
                HERE / "rua_options/menu.py",
                HERE / "rua_anchor/menu.py",
                HERE / "rua_anchor/binding.py",
                HERE / "rua_compose/program.py",
                HERE / "rua_requests/score.py",
                HERE / "rua_requests/AgentRequests/stimuli.py",
            ]
        },
        inputs=[
            dict(
                index=i,
                group=kind,
                words=words,
                initial=sha256(a.tobytes()).hexdigest(),
                parked=sha256(b.tobytes()).hexdigest(),
                board=board.dump(),
            )
            for i, kind, words, a, b, board in items
        ],
    )
    records = report / "choices.jsonl"
    registry = report / "study.json"
    if generate:
        marker = Path(os.environ["RUA_SERVER"])
        checkpoint.verify("27b", marker)
        assert live(marker)["cpu_blocks"] == 18
        report.mkdir(parents=True, exist_ok=False)
        registry.write_text(
            json.dumps(plan, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
        )
        with records.open("x") as f:
            for i, kind, words, a, b, board in items:
                choice = entry.choose(a, words, "27b")
                row = dict(
                    index=i,
                    group=kind,
                    words=words,
                    board=board.dump(),
                    selection=choice,
                )
                if choice["text"] == "G":
                    row["decision"] = menu.propose(b, board, words, "27b")
                    if row["decision"]["text"] != "STOP":
                        proposal = decode(board, row["decision"]["text"])
                        row["approval"] = menu.review(board, proposal, words, "27b")
                f.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
                f.flush()
                print(
                    i,
                    kind,
                    choice["text"],
                    row.get("decision", {}).get("choice"),
                    row.get("approval", {}).get("choice"),
                    result(i, kind, row),
                    flush=True,
                )
    assert digest(json.loads(registry.read_bytes())) == digest(plan)
    rows = list(map(json.loads, records.read_text().splitlines()))
    totals = {k: Counter() for k in ("original", "changed")}
    for row, (i, kind, words, a, b, board) in zip(rows, items, strict=True):
        assert (row["index"], row["group"], row["words"]) == (i, kind, words)
        assert digest(row["board"]) == digest(board.dump())
        attest(entry.packet(a, words, "27b"), row["selection"])
        if row["selection"]["text"] == "G":
            attest(menu.goal_packet(b, board, words, "27b"), row["decision"])
        totals[kind][result(i, kind, row)] += 1
    summary = dict(
        study=digest(plan),
        responses=sha256(records.read_bytes()).hexdigest(),
        totals=totals,
    )
    out = report / "outcomes.json"
    if generate:
        out.write_text(json.dumps(summary, indent=2) + "\n")
    assert json.loads(out.read_bytes()) == summary
    print("Verified paired inferences", totals)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--report", type=Path, required=True)
    p.add_argument("--generate", action="store_true")
    a = p.parse_args()
    run(a.source, a.report, a.generate)
