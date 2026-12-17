"""Require the new button mask at selection, in both plans, and throughout execution."""

from rua_dojo.protocol import ROOT
from rua_button_veto.panel import verify
from rua_button_veto.permission import restriction
from rua_button_veto.protocol import sources
from verify_rua_requests import grade_user, report
from verify_rua_turns import check_trace as base

REPORT = ROOT / "docs/agent-rua/stage5/button-veto"


def check_trace(rows, *, model):
    result = base(rows, model=model, verify_reading=verify)
    rule = restriction(rows[0]["instruction"])
    if rule != "unchanged":
        assert result["selection"] != "K"
        if rule == "decline":
            assert result["selection"] == "X"
        for row in rows:
            assert row["phase"] not in {"press", "above_button", "over_button"}
            for event in row["events"]:
                assert event["event"] not in {
                    "acknowledge",
                    "bottom",
                    "button_returned",
                }
                if event["event"] == "assignment":
                    assert event["signal"] == "-" and not event["confirmations"]
        detail = result["detail"]
        if result["selection"] == "G" and detail.get("options"):
            for key in ("choice", "reverse"):
                if key in detail:
                    assert detail[key] == "X" or detail[key].endswith(" -")
    result["detail"]["restriction"] = rule
    return result


def grade(data, root):
    return grade_user(
        data,
        root,
        "AgentButtonVeto",
        "rua-button-veto-1",
        sources,
        check_trace,
        "button_veto",
        "AgentButtonVeto",
    )


if __name__ == "__main__":
    report(__doc__, REPORT, grade)
