"""Pin the version with object and pad descriptions and typed confirmation rules."""

from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_uncover.protocol import (  # noqa: E402
    build as parent,
    register,
    source_tree,
    sources as original,
)


def sources():
    return original() | source_tree(HERE)


def build(a):
    if (a.bench / "XPolicyLab/policy/AgentCompose").resolve() != HERE / "AgentCompose":
        raise ValueError("Incorrect policy path")
    plan = parent(a)
    plan["sources"].update(sources())
    plan.update(
        adapter="AgentCompose",
        schema="rua-compose-1",
        menu=(
            "H,S,P,K,G,X from live overview and instruction. G: use object labels "
            "and final pad assignments from RGB. Independently infer the per-pad "
            "occupants, confirmations and required ordering from text and the "
            "observed initial occupancy. No proposal is sent to the second request."
        ),
        control_change=(
            "Compare two bounded transfer programs. Honor explicit sequence or plan "
            "into measured vacancies, with no confirmation, after every transfer, "
            "or once at the end. Check each placement and use the contact and "
            "release requirements of AgentUncover. Stop on changed instruction."
        ),
    )
    return plan


if __name__ == "__main__":
    register(build)
