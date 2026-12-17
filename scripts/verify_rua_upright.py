"""Verify the alternate grasp before contact, new wording and the known failure."""

from rua_dojo.protocol import ROOT
from rua_upright.AgentUpright.stimuli import speak
from rua_upright.protocol import KEYS, design, sources
from verify_rua_button_veto import check_trace as base
from verify_rua_requests import grade_user, report

REPORT = ROOT / "docs/agent-rua/stage5/upright"


def audit_choices(rows):
    changed = 0
    for row in rows:
        events = row["events"]
        for j, e in enumerate(events):
            if e["event"] == "bind":
                assert j and events[j - 1]["event"] == "approach_choice"
            if e["event"] != "approach_choice":
                continue
            assert j and events[j - 1]["event"] == "transfer"
            bind = events[j + 1]
            assert bind["event"] == "bind" and bind["side"] == e["selected"]
            assert e["final"] == [bind["pick"]["tilt"], bind["place"]["tilt"]]
            assert 0 <= min(e["initial"] + e["final"])
            assert max(e["final"]) <= max(e["initial"]) <= 0.32
            if e["default"] != e["selected"]:
                assert {e["default"], e["selected"]} == {"left", "right"}
                assert e["initial"][0] > 0 and e["final"][0] == 0
                changed += 1
            else:
                assert e["initial"] == e["final"]
    return changed


def check_trace(rows, *, model):
    result = base(rows, model=model)
    if result["selection"] == "G":
        result["detail"]["alternate_grasp"] = audit_choices(rows)
    return result


def grade(data, root):
    result = grade_user(
        data,
        root,
        "AgentUpright",
        "rua-upright-1",
        sources,
        check_trace,
        "upright",
        "AgentUpright",
        register=design,
        utterance=speak,
        keys=KEYS,
    )
    rows = result["rows"]
    result["all"].update(
        reworded=sum(r["passed"] for r in rows[:6]),
        matched=rows[6]["passed"],
        switches=sum(r["detail"].get("alternate_grasp", 0) for r in rows),
    )
    return result


if __name__ == "__main__":
    report(__doc__, REPORT, grade)
