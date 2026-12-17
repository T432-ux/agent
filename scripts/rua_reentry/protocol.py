"""Keep the timed intervention design. Bound survey motion after an open-hand reset."""

from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from rua_pending.protocol import build as pending, sources as original  # noqa: E402
from rua_uncover.protocol import register, source_tree  # noqa: E402


def sources():
    return original() | source_tree(HERE)


def build(a):
    if (a.bench / "XPolicyLab/policy/AgentReentry").resolve() != HERE / "AgentReentry":
        raise ValueError("Incorrect re-entry policy path")
    plan = pending(a)
    plan["sources"].update(sources())
    plan.update(
        adapter="AgentReentry",
        schema="rua-reentry-1",
        reentry=(
            "Do not double the measured survey offset on a restart. Keep the initial "
            "measured open-hand pose when that pose already matches the usual outward "
            "offset within the servo arrival tolerance. Reject base targets outside "
            "the pose solver envelope. Do not change model prompts or tasks."
        ),
    )
    return plan


if __name__ == "__main__":
    register(build)
