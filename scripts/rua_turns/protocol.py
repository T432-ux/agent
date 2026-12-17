"""Register the bounded action panel with a separate check for imposed order."""

from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_anchor.protocol import build as parent, sources as original  # noqa: E402
from rua_uncover.protocol import register, source_tree  # noqa: E402


def sources():
    return (
        original()
        | source_tree(HERE)
        | source_tree(HERE.parent / "rua_options")
        | source_tree(HERE.parent / "rua_choices")
    )


def build(a):
    if (a.bench / "XPolicyLab/policy/AgentTurns").resolve() != HERE / "AgentTurns":
        raise ValueError("Incorrect policy path")
    plan = parent(a)
    plan["sources"].update(sources())
    plan.update(
        adapter="AgentTurns",
        schema="rua-turns-1",
        menu=(
            "H,S,P,K,G,X from the live overview. G enumerates all shortest plans up "
            "to eight steps and 12 options. Larger menus use the original-site interface. "
            "Present two independently numbered action lists on the same photograph. "
            "Do not share answers between the requests."
        ),
        control_change=(
            "Compare net goals, counts and timing of confirmations. If several shortest "
            "paths exist to the second goal, ask about imposed order and bind the first "
            "mover only when requested. Reject any contradiction with the first path. "
            "Use measured transfers, post-release occupancy, bounded re-observation and "
            "contact/withdrawal checks. No task IDs, hidden physics or scores."
        ),
    )
    return plan


if __name__ == "__main__":
    register(build)
