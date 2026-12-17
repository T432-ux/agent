"""Verify identity binding, order intersection and every stationary re-observation."""

from functools import partial

from rua_anchor.binding import decode, reconcile
from rua_anchor.menu import check
from rua_anchor.protocol import sources
from rua_dojo.protocol import ROOT
from rua_revision.checkpoint import profile
from verify_rua_compose import board_from
from verify_rua_layout import check_trace as layout_trace
from verify_rua_panel import grade_menu
from verify_rua_uncover import aggregate, evidence, report

REPORT = ROOT / "docs/agent-rua/stage5/anchor"


def assignment(view, text, reply):
    board = board_from(view)
    plan, why = reconcile(board, decode(board, text), reply["readback"])
    assert not why and plan is not None
    return plan


def checks(rows):
    pending = []
    waits = 0
    recovered = 0
    for row in rows:
        if row["phase"] == "reobserve" and row["action"] is not None:
            assert row["saved"]
            assert all(v == row["state"][k] for k, v in row["action"].items())
            assert row["events"][-1]["event"] == "reobserve"
        for e in row["events"]:
            if e["event"] == "reobserve":
                assert row["phase"] == "reobserve" and row["action"] is not None
                assert e["attempt"] == len(pending) < 4
                assert e["matched"] in (0, 1) and e["stage"] in ("placed", "confirmed")
                if pending:
                    assert e["tick"] == pending[-1]["tick"] + 1
                    assert (
                        e["turn"] == pending[-1]["turn"]
                        and e["stage"] == pending[-1]["stage"]
                    )
                    assert not (e["matched"] and pending[-1]["matched"])
                else:
                    assert not e["matched"]
                pending.append(e)
                waits += 1
            elif e["event"] == "occupancy":
                assert e["extra"] == len(pending)
                if pending:
                    last = pending[-1]
                    assert last["matched"] == 1 and e["tick"] == last["tick"] + 1
                    assert last["turn"] == e["turn"] and last["stage"] == e["stage"]
                    recovered += 1
                    pending.clear()
            elif pending:
                assert e["event"] == "reason" and row["terminal"] == "stopped"
    assert not pending or rows[-1]["terminal"] != "finished"
    return dict(waits=waits, recovered=recovered)


def check_trace(rows, *, model, verify_reading=check):
    result = layout_trace(
        rows, readback=True, uncover=True, compile_assignment=assignment
    )
    if result["selection"] != "G":
        return result
    events = [e for row in rows for e in row["events"]]
    result["detail"].update(checks(rows))
    approvals = [e for e in events if e["event"] == "approval"]
    if approvals:
        view = next(e for e in events if e["event"] == "board")
        proposal = next(e for e in events if e["event"] == "decision")
        assert view["tick"] == proposal["tick"] == approvals[0]["tick"]
        board = board_from(view)
        plan = decode(board, proposal["response"]["text"])
        reply = approvals[0]["response"]
        verify_reading(board, plan, rows[0]["instruction"], profile(model), reply)
        result["detail"].update(readback=reply["readback"], rejected=reply["rejected"])
    return evidence(rows, result)


def grade(data, root):
    return aggregate(
        grade_menu(
            data,
            root,
            "AgentAnchor",
            "rua-anchor-1",
            sources,
            partial(check_trace, model=data[1]["protocol"]["profile"]),
            "anchor",
        )
    )


if __name__ == "__main__":
    report(__doc__, REPORT, grade)
