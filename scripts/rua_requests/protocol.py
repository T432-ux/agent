"""Register an isolated user intervention and its evaluator, never a leaderboard run."""

from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_compose.protocol import build as parent, sources as original  # noqa: E402
from rua_uncover.protocol import register, source_tree  # noqa: E402
from rua_requests.AgentRequests.stimuli import CASES, CANCEL  # noqa: E402
from rua_requests.score import KEY  # noqa: E402


def sources():
    return original() | source_tree(HERE)


def design(count):
    return dict(
        requests=list(CASES[:count]),
        scoring=[list(k) for k in KEY[:count]],
        interruption=dict(index=9, tick=6, words=CANCEL),
        policy="AgentCompose",
    )


def build(a):
    if (
        a.bench / "XPolicyLab/policy/AgentRequests"
    ).resolve() != HERE / "AgentRequests":
        raise ValueError("Incorrect intervention path")
    if not (
        a.task == "swap_blocks" and a.count == a.earlier and 1 <= a.count <= len(CASES)
    ):
        raise ValueError("Expected a prefix of the registered user interventions")
    plan = parent(a)
    plan["sources"].update(sources())
    plan.update(
        adapter="AgentRequests",
        schema="rua-requests-1",
        intervention=design(a.count),
        analysis=(
            "Local instruction interventions on previously tested layouts. Use only "
            "the presented instruction, measured transfers (>30 mm lift and within "
            "30 mm of the destination, within 12 mm of resting height for three "
            "samples), and press/release (<50%, >90%) order to score. Record the "
            "unmodified native result separately: it evaluates a different instruction. "
            "Never merge interventions into benchmark scores."
        ),
    )
    return plan


if __name__ == "__main__":
    register(build)
