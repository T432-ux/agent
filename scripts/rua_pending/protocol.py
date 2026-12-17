"""Pin an external concurrent operator, the same policy, and a separate scorer."""

from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from rua_pending.AgentPending.stimuli import DELAY_SECONDS, TRIALS  # noqa: E402
from rua_requests.AgentRequests.stimuli import CASES  # noqa: E402
from rua_requests.protocol import sources as fixtures  # noqa: E402
from rua_turns.protocol import build as parent, sources as policy  # noqa: E402
from rua_uncover.protocol import register, source_tree  # noqa: E402


def sources():
    return policy() | fixtures() | source_tree(HERE)


def design():
    return dict(
        policy="AgentTurns",
        requests=[
            dict(tick=tick, key=key, replacement=CASES[key] if key != 9 else None)
            for tick, key in TRIALS
        ],
        scheduled_delay_seconds=DELAY_SECONDS,
        allowed_restarts=1,
        transport="local explicit cancel or replacement at the single-action boundary",
        scoring="separate dispatch, measured transfers, switch travel, and final claim",
    )


def build(a):
    if (a.bench / "XPolicyLab/policy/AgentPending").resolve() != HERE / "AgentPending":
        raise ValueError("Incorrect local deployment")
    if not (
        a.seed == 1
        and a.task == "swap_blocks"
        and a.model == "27b"
        and a.count == a.earlier == len(TRIALS)
    ):
        raise ValueError("Expected the six registered intervention layouts")
    plan = parent(a)
    plan["sources"].update(sources())
    plan.update(
        adapter="AgentPending",
        schema="rua-pending-1",
        intervention=design(),
        analysis=(
            "Simulated operator updates during a synchronous inference. Require an "
            "actual overlapping call, suppression of its output, no old movement, "
            "and an independent physical check. Start a new policy on the current "
            "observation only for a replacement and an open-hand prefix. Separate "
            "explicit cancellations from language changes. No live audio or hardware."
        ),
    )
    return plan


if __name__ == "__main__":
    register(build)
