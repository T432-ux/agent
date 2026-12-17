"""Repeat the previously registered interventions with the revised policy."""

from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_anchor.protocol import build as anchor, sources as policy  # noqa: E402
from rua_requests.protocol import build as original, sources as fixture  # noqa: E402
from rua_uncover.protocol import register, source_tree  # noqa: E402


def sources():
    return policy() | fixture() | source_tree(HERE)


def build(a):
    if (
        a.bench / "XPolicyLab/policy/AgentAnchorRequests"
    ).resolve() != HERE / "AgentAnchorRequests":
        raise ValueError("Incorrect intervention path")
    plan = original(a)
    config = anchor(a)
    plan["sources"].update(sources())
    plan["intervention"]["policy"] = "AgentAnchor"
    plan.update(
        adapter="AgentAnchorRequests",
        schema="rua-anchor-requests-1",
        menu=config["menu"],
        control_change=config["control_change"],
    )
    return plan


if __name__ == "__main__":
    register(build)
