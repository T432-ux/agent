"""A distinct repeatable event trigger for short inference windows."""

from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_live_gpu.protocol import build as parent, sources as original  # noqa: E402
from rua_steady.protocol import sources as steady  # noqa: E402
from rua_uncover.protocol import register, source_tree  # noqa: E402


def sources():
    return original() | steady() | source_tree(HERE)


def build(a):
    if (a.bench / "XPolicyLab/policy/AgentRapid").resolve() != HERE / "AgentRapid":
        raise ValueError("Wrong deployment")
    plan = parent(a)
    plan["sources"].update(sources())
    plan["intervention"].update(
        policy="AgentRapid",
        trigger="After the second new observation following the same outbound cue, before dispatch. Include all misses.",
        scheduled_delay_seconds=None,
        trigger_frames=2,
        transport="A separate thread delivers one change at the observation boundary. Join before dispatch. Check generation on every joint command. No restart after contact.",
    )
    plan.update(
        adapter="AgentRapid",
        schema="rua-rapid-1",
        menu="Same initial selector. AgentSteady order and placement verification on current geometry.",
        control_change="Same Watch and re-binding. A measured, already parked arm may use one shared hold before planning. Defer camera compression. Never reuse an answer after a request change.",
        analysis="Retain continuous capture and strict per-inference overlap of two new views. Also require two distinct scene images. Show cancellations, physical changes, claims, old dispatch and replacement latencies separately. Do not pool with timer-triggered trials.",
    )
    return plan


if __name__ == "__main__":
    register(build)
