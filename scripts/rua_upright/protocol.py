"""Six reworded instructions and one exact placement diagnostic, all on seen layouts."""

from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_button_veto.protocol import sources as original  # noqa: E402
from rua_requests.score import KEY  # noqa: E402
from rua_turns_intervention.protocol import build as parent  # noqa: E402
from rua_uncover.protocol import register, source_tree  # noqa: E402
from rua_upright.AgentUpright.stimuli import CASES  # noqa: E402


# Only the independent evaluator uses these indices. The controller cannot
# request a case, a layout, or an intended contact schedule.
KEYS = (3, 5, 4, 1, 2, 0, 6)


def sources():
    return original() | source_tree(HERE)


def design(count):
    if count != len(KEYS):
        raise ValueError("Incomplete set of registered requests")
    return dict(
        requests=list(CASES),
        scoring=[list(KEY[i]) for i in KEYS],
        policy="AgentUpright",
        matched_index=6,
        reworded=list(range(6)),
    )


def build(a):
    if (a.bench / "XPolicyLab/policy/AgentUpright").resolve() != HERE / "AgentUpright":
        raise ValueError("Incorrect deployment path")
    if a.seed != 1 or a.model != "27b" or a.earlier != len(CASES):
        raise ValueError("Use only the seven seen diagnostic layouts")
    plan = parent(a)
    plan["sources"].update(sources())
    plan.update(
        schema="rua-upright-1",
        adapter="AgentUpright",
        intervention=design(a.count),
        control_change=(
            "Retain both menus and the explicit global button veto. For a tilted "
            "initial pick on a flat placement, prefer the other arm only if its "
            "normal transfer preflight succeeds, it can pick vertically, reaches "
            "the same support and does not increase maximum tilt. Preserve all "
            "wrist and occupancy checks. Keep the six new formulations separate "
            "from the one known placement failure."
        ),
    )
    return plan


if __name__ == "__main__":
    register(build)
