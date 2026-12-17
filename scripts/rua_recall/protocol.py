"""Paired test of a one-bit early revocation, preserving input and action checks."""

from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_reentry.protocol import build as parent, sources as original  # noqa: E402
from rua_uncover.protocol import register, source_tree  # noqa: E402

CHANGE = (
    "One outstanding request. The same simulated operator closes the client "
    "gate first and publishes one revocation bit during the RPC. Immediately "
    "before a separate review, check that bit. Skip the review if revoked. "
    "Never forward the old candidate. Reset only with an open grasp before "
    "contact. Retain all other reentry, timing, scoring and model settings."
)


def sources():
    return original() | source_tree(HERE)


def build(a):
    if (a.bench / "XPolicyLab/policy/AgentRecall").resolve() != HERE / "AgentRecall":
        raise ValueError("Incorrect policy path")
    plan = parent(a)
    plan["sources"].update(sources())
    plan.update(adapter="AgentRecall", schema="rua-recall-1", recall=CHANGE)
    return plan


if __name__ == "__main__":
    register(build)
