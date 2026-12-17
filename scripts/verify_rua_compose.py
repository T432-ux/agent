"""Audit the authorized steps and the corresponding independent physical evidence."""

from functools import partial
from types import SimpleNamespace

from rua_compose.menu import check
from rua_compose.program import compile_plan
from rua_compose.protocol import sources
from rua_dojo.protocol import ROOT
from rua_revision.checkpoint import profile
from verify_rua_layout import check_trace as layout_trace
from verify_rua_panel import grade_menu
from verify_rua_uncover import aggregate, evidence, report

REPORT = ROOT / "docs/agent-rua/stage5/compose"


def board_from(view):
    pads = view["pads"]
    return SimpleNamespace(
        state=tuple(view["state"]),
        pads=pads,
        switches=view["switches"],
        centres=lambda: tuple(p["xy"] for p in pads),
    )


def assignment(view, text, _approval):
    return compile_plan(board_from(view), text)


def check_trace(rows, *, model):
    result = layout_trace(
        rows, readback=True, uncover=True, compile_assignment=assignment
    )
    if result["selection"] != "G":
        return result
    events = [e for row in rows for e in row["events"]]
    approvals = [e for e in events if e["event"] == "approval"]
    if approvals:
        view = next(e for e in events if e["event"] == "board")
        proposal = next(e for e in events if e["event"] == "decision")
        assert view["tick"] == proposal["tick"] == approvals[0]["tick"]
        board = board_from(view)
        plan = compile_plan(board, proposal["response"]["text"])
        reply = approvals[0]["response"]
        why = check(board, plan, rows[0]["instruction"], profile(model), reply)
        result["detail"].update(readback=reply["readback"], rejected=why)
    return evidence(rows, result)


def grade(data, root):
    return aggregate(
        grade_menu(
            data,
            root,
            "AgentCompose",
            "rua-compose-1",
            sources,
            partial(check_trace, model=data[1]["protocol"]["profile"]),
            "compose",
        )
    )


if __name__ == "__main__":
    report(__doc__, REPORT, grade)
