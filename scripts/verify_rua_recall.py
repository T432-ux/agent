"""Check the single-bit revocation notice against the two independent clocks."""

from rua_dojo.protocol import ROOT
from rua_recall.protocol import CHANGE, sources
from verify_rua_pending import grade_group, report

REPORT = ROOT / "docs/agent-rua/stage5/recall"


def notified(log, raw):
    """Derive the replay interrupt from the simulator-side journal."""
    updates = [m for m in log[:-1] if m["update"]]
    if not updates:
        return False
    (message,) = updates
    update = message["update"]
    assert update["accepted"] <= update["notified"] <= update["cleared"]
    assert message["received"] <= update["cleared"] <= message["completed"]
    row = raw[-1]
    assert row["tick"] == message["seq"]
    proposals = [e["response"] for e in row["events"] if e["event"] == "decision"]
    if not proposals:
        return False
    (proposal,) = proposals
    if not proposal["sent"] < update["notified"] < proposal["end"]:
        return False
    names = [e["event"] for e in row["events"]]
    assert names[names.index("decision") + 1 :] == ["review_revoked"]
    assert row["phase"] == "return"
    assert not message["valid"] and message["committed"] is None
    return True


def grade(data, root):
    assert data[1]["protocol"]["recall"] == CHANGE
    return grade_group(
        data, root, "AgentRecall", "rua-recall-1", sources, check_signal=notified
    )


if __name__ == "__main__":
    report(__doc__, REPORT, grade)
