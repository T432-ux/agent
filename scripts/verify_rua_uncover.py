"""Verify measured contact, release evidence and re-observation after retreat."""

from functools import partial

from rua_dojo.protocol import ROOT
from rua_intervention_report import run_report
from rua_uncover.protocol import sources
from verify_rua_readback import check_trace as previous
from verify_rua_panel import check_joint, grade_menu, sliding

REPORT = ROOT / "docs/agent-rua/stage5/uncover"


def evidence(rows, result):
    if result["selection"] != "G":
        return result
    active = False
    loaded = False
    retreat = False
    controls = []
    for row in rows:
        for e in row["events"]:
            if e["event"] == "acknowledge":
                assert not active
                active = True
            elif e["event"] == "bottom":
                assert active and not loaded
                loaded = True
            elif e["event"] == "released":
                assert loaded and not retreat
                retreat = True
            elif e["event"] == "button_returned":
                assert retreat and row["saved"]
                controls.append(e["source"])
                active = loaded = retreat = False
        if row["action"] and row["phase"] == "press":
            assert active and not loaded
        if row["action"] and retreat:
            assert row["phase"] in ("clear_button", "leave_button")
    if result["claim"]:
        assert not active
    result["detail"].update(
        immediate=controls.count("immediate"),
        uncovered=controls.count("wrist_and_retreat"),
    )
    return result


def check_trace(rows, *, model):
    return evidence(rows, previous(rows, model=model, uncover=True))


def aggregate(result):
    details = [r["detail"] for r in result["rows"] if r["selection"] == "G"]
    for key in (
        "assigned",
        "planned",
        "moved",
        "placed",
        "pressed",
        "released",
        "seen",
        "immediate",
        "uncovered",
    ):
        result["all"][key] = sum(r[key] for r in details)
    return result


def grade(data, root):
    return aggregate(
        grade_menu(
            data,
            root,
            "AgentUncover",
            "rua-uncover-1",
            sources,
            partial(check_trace, model=data[1]["protocol"]["profile"]),
            "uncover",
        )
    )


def report(description, directory, grader, *, capture=sliding.capture):
    run_report(
        description,
        directory,
        "episodes.jsonl.xz",
        "study.json",
        capture,
        grader,
        check_joint,
        (
            "n",
            "native",
            "selection",
            "assigned",
            "placed",
            "pressed",
            "seen",
            "uncovered",
            "false_finish",
            "status",
        ),
    )


if __name__ == "__main__":
    report(__doc__, REPORT, grade)
