"""Pin address binding, order reconciliation and bounded stationary re-observation."""

from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_compose.protocol import build as parent, sources as original  # noqa: E402
from rua_uncover.protocol import register, source_tree  # noqa: E402


def sources():
    return original() | source_tree(HERE)


def build(a):
    if (a.bench / "XPolicyLab/policy/AgentAnchor").resolve() != HERE / "AgentAnchor":
        raise ValueError("Incorrect policy path")
    plan = parent(a)
    plan["sources"].update(sources())
    plan.update(
        adapter="AgentAnchor",
        schema="rua-anchor-1",
        menu=(
            "H,S,P,K,G,X. G supports moving one or several objects. Ground goals by "
            "their original owners, preserving spare pad digits. Independently read "
            "the desired occupants of these sites from the original observations "
            "and request alone."
        ),
        control_change=(
            "Intersect shortest unconstrained plans with explicit orders. Require "
            "matching destinations and confirmation events. On a missing contour "
            "hold current joints and obtain at most four more observations until "
            "two successive checks pass. No retry on measured contradiction."
        ),
    )
    return plan


if __name__ == "__main__":
    register(build)
