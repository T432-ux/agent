"""Continuous public frames under a pre-contact operator change."""

from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_guarded.protocol import build as parent, sources as base  # noqa: E402
from rua_uncover.protocol import register, source_tree  # noqa: E402


def sources():
    return base() | source_tree(HERE)


def build(a):
    if (a.bench / "XPolicyLab/policy/AgentLive").resolve() != HERE / "AgentLive":
        raise ValueError("Wrong deployment")
    plan = parent(a)
    if plan["suite"] != "interrupt":
        raise ValueError("Use all six operator changes")
    plan["sources"].update(sources())
    plan["intervention"].update(
        policy="AgentLive",
        trigger="The original logical query (initial selection for one, planning for five). Start the 500 ms operator timer upon observing its outbound cue. Verify overlap in recorded model timestamps.",
        transport="A separate timer publishes a single change. Check generation at every command, including holds. Reset only before first contact with both hands open.",
    )
    plan.update(
        adapter="AgentLive",
        schema="rua-live-1",
        control_change="Same selection and guarded planning. During inference check observed images and joints at each simulator step while holding position. Rebind on current board before contact. No goal or intervention ID reaches the controller.",
        analysis="Keep each episode including non-overlap or early stops. Separate admission, reaction, passive holds, first changed joint, and first transfer. Independent grading against the changed request and separate original-task reward. No live microphone or physical robot.",
    )
    return plan


if __name__ == "__main__":
    register(build)
