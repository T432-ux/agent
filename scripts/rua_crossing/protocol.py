"""Freeze the in-motion controller and compare the same requests across layouts."""

import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_transit.protocol import sources as original  # noqa: E402
from rua_resident.setting import setting  # noqa: E402
from rua_turns.protocol import build as base  # noqa: E402
from rua_uncover.protocol import register, source_tree  # noqa: E402
from rua_crossing.AgentCrossing.stimuli import CORRECTIONS  # noqa: E402

GOALS = (
    ("return", "off"),
    ("exchange", "end"),
    ("single", "off"),
    ("hold", "off"),
    ("single", "end"),
    ("return", "off"),
    ("exchange", "off"),
    ("single", "off"),
    ("reject", "off"),
    ("single", "end"),
)
EXPECTED = GOALS + GOALS[3:] + GOALS[:3]


def sources():
    return original() | source_tree(HERE)


def build(a):
    if (a.task, a.seed, a.count, a.earlier, a.model) != (
        "swap_blocks",
        2,
        20,
        10,
        "27b",
    ):
        raise ValueError("Unregistered in-flight comparison")
    for name in ("Crossing", "Transit", "Revised", "Midcourse", "Live", "Requests"):
        if (a.bench / ("XPolicyLab/policy/Agent" + name)).resolve() != HERE.parent / (
            "rua_" + name.lower()
        ) / ("Agent" + name):
            raise ValueError("Wrong local deployment")
    plan = base(a)
    if (
        "LLAMA_ARG_OVERRIDE_TENSOR" in os.environ
        or os.environ.get("GGML_CUDA_ENABLE_UNIFIED_MEMORY") != "0"
        or "tensor_placement" in plan
    ):
        raise ValueError("Unexpected tensor placement")
    if len(set(plan["layouts"])) != 20 or len(set(CORRECTIONS)) != 10:
        raise ValueError("Unexpected repeated stimulus or layout")
    plan["sources"].update(sources())
    plan.update(
        adapter="AgentCrossing",
        schema="rua-crossing-1",
        suite="held",
        gpu=setting(),
        menu="Use the unchanged AgentTransit model server, sensory gate and both decisions.",
        intervention=dict(
            policy="AgentCrossing",
            trigger="During first carry, at least 30 mm measured and 34 to 70 percent of planned horizontal progress",
            words=list(CORRECTIONS),
        ),
        scoring=[list(x) for x in EXPECTED],
        control_change="Only the external operator text, seed and layout prefix differ. No changes to the deployed model or the controller.",
        analysis="The same 10 bilingual amendments on seed 2 layouts 0-9 (seen in stage five) and 10-19 (first use, rotated order). Score all 8 landings, one hold, one refusal separately in each stratum. Keep failures before the event. Record stale commands only for accepted events. Never tune on the primary stratum.",
    )
    return plan


if __name__ == "__main__":
    register(build)
