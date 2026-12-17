"""Pre-register the same operator evaluations with an explicit button veto."""

from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_turns_intervention.protocol import build as parent, sources as original  # noqa: E402
from rua_uncover.protocol import register, source_tree  # noqa: E402


def sources():
    return original() | source_tree(HERE)


def build(a):
    if (
        a.bench / "XPolicyLab/policy/AgentButtonVeto"
    ).resolve() != HERE / "AgentButtonVeto":
        raise ValueError("Incorrect policy path")
    if a.count != 10 or a.seed != 1 or a.model != "27b":
        raise ValueError("Use all ten registered development requests")
    plan = parent(a)
    plan["sources"].update(sources())
    plan["intervention"]["policy"] = "AgentButtonVeto"
    plan.update(
        schema="rua-button-veto-1",
        adapter="AgentButtonVeto",
        confirmation_veto=(
            "For an explicit unconditional button prohibition in the operator text, "
            "remove the standalone key tool and all confirmation codes in both "
            "layout menus. Check again before accepting a plan and before pressing. "
            "Decline conflicting global clauses. This cannot select a transfer path "
            "or object. Retain original timings, replanning and physical grading."
        ),
    )
    return plan


if __name__ == "__main__":
    register(build)
