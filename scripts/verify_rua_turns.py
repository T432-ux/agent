"""Verify observed panels, the independent ordering question and actual contact."""

from functools import partial
from hashlib import sha256
import re

from rua_dojo.protocol import ROOT
from rua_options import menu
from rua_options.actions import options
from rua_turns.priority import verify
from rua_turns.protocol import sources
from verify_rua_anchor import check_trace as parent
from verify_rua_compose import board_from
from verify_rua_panel import grade_menu, sliding
from verify_rua_uncover import aggregate, report

REPORT = ROOT / "docs/agent-rua/stage5/turns"


def check_trace(rows, *, model, verify_reading=verify):
    result = parent(rows, model=model, verify_reading=verify_reading)
    if result["selection"] != "G":
        return result
    events = {e["event"]: e for r in rows for e in r["events"]}
    if "decision" not in events:
        return result
    board = board_from(events["board"])
    choice = events["decision"]["response"]
    n = len(options(board))
    assert choice["text"] == menu.convert(board, choice["choice"], inverse=False)
    assert 0 < choice["output_tokens"] <= (10 if n else 80)
    result["detail"].update(options=n, choice=choice["choice"])
    if "approval" in events and n:
        reply = events["approval"]["response"]
        assert re.fullmatch("[a-f0-9]{64}", reply["image_sha256"])
        assert choice["image_sha256"] == reply["image_sha256"]
        order = reply["order"]
        result["detail"].update(
            reverse=reply["panel"]["text"],
            suggestion=reply["suggestion"],
            constraint=order["text"] if order else None,
        )
        if order:
            result["calls"] += 1 + int(order["item"] is not None)
    return result


def evidence(log):
    text = re.sub(r"\x1b\[[0-9;]*m", "", log.decode("utf-8", "replace"))
    return dict(
        sha256=sha256(log).hexdigest(),
        lines=[
            line.strip()
            for line in text.splitlines()
            if "Unstable envs:" in line or "Unstable nums:" in line
        ],
        completed="[main] removed resume manifest " in text
        and "(eval completed)" in text,
    )


def capture(root, bench, name):
    data = sliding.capture(root, bench, name)
    if len(data[3]) != len(data[1]["protocol"]["layouts"]):
        data.append(evidence((root / f"{name}.log").read_bytes()))
    return data


def excluded(data, root):
    if len(data) == 6:
        return ()
    assert len(data) == 7
    name, study, official, raw, history, tips, proof = data
    p = study["protocol"]
    assert history is None and proof["completed"]
    assert re.fullmatch("[a-f0-9]{64}", proof["sha256"])
    if root is not None:
        assert evidence((root / f"{name}.log").read_bytes()) == proof
    n = len(raw)
    assert n == len(tips) == official["eval_time"] == len(p["layouts"]) - 1
    assert n > 0 and not p["development_ids"]
    # Permit exactly one trailing unstable reset. There is no action trace for
    # that layout. Do not infer alignment after a gap in the middle of a run.
    expected = []
    passed = 0
    for i in range(n):
        row = official["details"][str(i)]
        assert row["layout_id"] == i and "error" not in row
        passed += row["success"]
        expected.append(
            f"Success nums: {passed}, Fail nums: {i + 1 - passed}, Unstable nums: 0"
        )
    assert proof["lines"] == expected + [
        "Unstable envs: [0]",
        f"Success nums: {passed}, Fail nums: {n - passed}, Unstable nums: 1",
    ]
    return (n,)


def grade(data, root, *, archived_reset=False):
    # The public camera packs omit the workstation's console log. The
    # archived reset sequence and its correspondence to the official result
    # must still pass excluded(). Local replay also requires the exact log.
    tail = excluded(data, None if archived_reset else root)
    result = aggregate(
        grade_menu(
            data[:6],
            root,
            "AgentTurns",
            "rua-turns-1",
            sources,
            partial(check_trace, model=data[1]["protocol"]["profile"]),
            "turns",
            excluded_tail=tail,
        )
    )
    if tail:
        result["unstable"] = list(tail)
    return result


if __name__ == "__main__":
    report(__doc__, REPORT, grade, capture=capture)
