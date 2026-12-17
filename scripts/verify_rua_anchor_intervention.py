"""Re-evaluate the same external instructions with bound original sites."""

from rua_anchor_intervention.protocol import sources
from rua_dojo.protocol import ROOT
from verify_rua_anchor import check_trace
from verify_rua_requests import grade_user, report

REPORT = ROOT / "docs/agent-rua/stage5/anchor-requests"


def grade(data, root):
    return grade_user(
        data,
        root,
        "AgentAnchorRequests",
        "rua-anchor-requests-1",
        sources,
        check_trace,
        "anchor",
        "AgentAnchor",
    )


if __name__ == "__main__":
    report(__doc__, REPORT, grade)
