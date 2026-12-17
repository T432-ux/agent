"""Re-evaluate the same external instructions with a measured action panel."""

from rua_turns_intervention.protocol import sources
from rua_dojo.protocol import ROOT
from verify_rua_turns import check_trace
from verify_rua_requests import grade_user, report

REPORT = ROOT / "docs/agent-rua/stage5/turns-requests"


def grade(data, root):
    return grade_user(
        data,
        root,
        "AgentTurnsRequests",
        "rua-turns-requests-1",
        sources,
        check_trace,
        "turns",
        "AgentTurns",
    )


if __name__ == "__main__":
    report(__doc__, REPORT, grade)
