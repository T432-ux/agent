"""Register in-motion events on the same inputs as the first lift study."""

import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_revised.protocol import sources as original  # noqa: E402
from rua_resident.setting import setting  # noqa: E402
from rua_turns.protocol import build as base  # noqa: E402
from rua_uncover.protocol import register, source_tree  # noqa: E402
from rua_midcourse.AgentMidcourse.stimuli import CORRECTIONS  # noqa: E402

from rua_midcourse.protocol import EXPECTED  # noqa: E402


def sources():
    return original() | source_tree(HERE)


def build(a):
    if (a.task, a.seed, a.count, a.earlier, a.model) != ("swap_blocks", 1, 7, 7, "27b"):
        raise ValueError("Unregistered mid-transfer study")
    for name in ("Transit", "Revised", "Midcourse", "Live", "Requests"):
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
    plan["sources"].update(sources())
    plan.update(
        adapter="AgentTransit",
        schema="rua-transit-1",
        suite="held",
        gpu=setting(),
        menu="AgentSense visual menu. During the first in-air transfer only, the entire command may be amended. The old pending action must not be submitted.",
        intervention=dict(
            policy="AgentTransit",
            trigger="During first carry, at least 30 mm measured and 34 to 70 percent of planned horizontal progress",
            words=list(CORRECTIONS),
        ),
        scoring=[list(x) for x in EXPECTED],
        control_change="Cancel the next in-flight proposal. Hold measured joint targets, command the original grip, require changing wrist and head RGB hashes, measured aperture, pose, edges and appearance. Two independent text-only readings of the new goal. Recheck path margin before continuing or returning overhead.",
        analysis="Paired with the first seven AgentRevised episodes on known layouts. Threshold set on public kinematics. Truth must show at least 30 mm lateral travel before amendment, at least 30 mm above the source, at least 20 mm remaining, and no more than 5 mm drift while waiting. For returns no low excursion away from the source and no extra forward travel over 5 mm. All prior timing and press checks. Score five landings, one hold, one refusal separately.",
    )
    return plan


if __name__ == "__main__":
    register(build)
