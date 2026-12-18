"""Pre-register corrections before committing the first lateral movement."""

import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_sense.protocol import sources as original  # noqa: E402
from rua_resident.setting import setting  # noqa: E402
from rua_turns.protocol import build as base  # noqa: E402
from rua_uncover.protocol import register, source_tree  # noqa: E402
from rua_midcourse.AgentMidcourse.stimuli import CORRECTIONS  # noqa: E402

EXPECTED = (
    ("return", "off"),
    ("single", "off"),
    ("exchange", "off"),
    ("single", "end"),
    ("hold", "off"),
    ("exchange", "end"),
    ("reject", "off"),
)


def sources():
    return original() | source_tree(HERE) | source_tree(HERE.parent / "rua_live")


def build(a):
    if (a.task, a.seed, a.count, a.earlier, a.model) != ("swap_blocks", 1, 7, 7, "27b"):
        raise ValueError("Unregistered mid-transfer study")
    for name in ("Midcourse", "Live", "Requests"):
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
        adapter="AgentMidcourse",
        schema="rua-midcourse-1",
        suite="held",
        gpu=setting(),
        menu="AgentSense visual menu. During the first confirmed lift only, the entire command may be amended. The old pending action must not be submitted.",
        intervention=dict(
            policy="AgentMidcourse",
            trigger="After first grip and sustained lift before lateral command admission",
            words=list(CORRECTIONS),
        ),
        scoring=[list(x) for x in EXPECTED],
        control_change="Preserve the grasp and read an overview plus the closure and elevated wrist views. Throughout the asynchronous answer keep observing the gripper, joint state and scene. Require a second independent interpretation of terminal state and button permission. No reset, new grasp or movement until authorized.",
        analysis="New language events on previously seen layouts. Score independent object displacement, lift, landing sequence, protected item, contacts, release, response and no obsolete command. In-air pause and unsupported request are separate from five placement tasks. No motion on an unconfirmed correction. No real robot.",
    )
    return plan


if __name__ == "__main__":
    register(build)
