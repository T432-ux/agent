"""Verify separate reconstruction of goals, all contact steps, and final scoring."""

from functools import partial
from types import SimpleNamespace

from rua_dojo.protocol import ROOT
from rua_intervention_report import run_report
from rua_layout.schedule import parse
from rua_readback.protocol import sources
from rua_readback.validate import check
from rua_revision.checkpoint import profile
from verify_rua_layout import check_trace as layout_trace
from verify_rua_panel import check_joint, grade_menu, sliding

REPORT = ROOT / "docs/agent-rua/stage5/readback"


def check_trace(rows, *, model, uncover=False):
    result = layout_trace(rows, readback=True, uncover=uncover)
    if result["selection"] != "G":
        return result
    events = [e for row in rows for e in row["events"]]
    approvals = [e for e in events if e["event"] == "approval"]
    if approvals:
        view = next(e for e in events if e["event"] == "board")
        proposal = next(e for e in events if e["event"] == "decision")
        event = approvals[0]
        assert view["tick"] == proposal["tick"] == event["tick"]
        pads = view["pads"]
        board = SimpleNamespace(
            state=tuple(view["state"]),
            switches=view["switches"],
            pads=pads,
            centres=lambda: tuple(p["xy"] for p in pads),
        )
        goal = parse(
            proposal["response"]["text"], board.state, len(pads), board.switches
        )
        reply = event["response"]
        why = check(board, goal, rows[0]["instruction"], profile(model), reply)
        result["detail"].update(readback=reply["readback"], rejected=why)
    return result


def grade(data, root):
    result = grade_menu(
        data,
        root,
        "AgentReadback",
        "rua-readback-1",
        sources,
        partial(check_trace, model=data[1]["protocol"]["profile"]),
        "readback",
    )
    details = [r["detail"] for r in result["rows"] if r["selection"] == "G"]
    for key in (
        "assigned",
        "planned",
        "moved",
        "placed",
        "pressed",
        "released",
        "seen",
    ):
        result["all"][key] = sum(r[key] for r in details)
    return result


if __name__ == "__main__":
    run_report(
        __doc__,
        REPORT,
        "episodes.jsonl.xz",
        "study.json",
        sliding.capture,
        grade,
        check_joint,
        (
            "n",
            "native",
            "selection",
            "assigned",
            "placed",
            "pressed",
            "false_finish",
            "status",
        ),
    )
