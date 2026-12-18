"""Pre-register corrections before committing the first lateral movement."""

import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_midcourse.protocol import sources as original  # noqa: E402
from rua_resident.setting import setting  # noqa: E402
from rua_turns.protocol import build as base  # noqa: E402
from rua_uncover.protocol import register, source_tree  # noqa: E402
from rua_midcourse.protocol import EXPECTED as PAIRED  # noqa: E402

# Keep simulator-only strings out of the model's imports.
import ast  # noqa: E402
from rua_midcourse.protocol import CORRECTIONS as OLD  # noqa: E402

assignment = ast.parse((HERE / "AgentRevised/stimuli.py").read_text()).body[-1]
assert isinstance(assignment, ast.Assign) and isinstance(assignment.value, ast.BinOp)
assert assignment.value.left.id == "PAIRED" and isinstance(assignment.value.op, ast.Add)
CORRECTIONS = OLD + ast.literal_eval(assignment.value.right)
EXPECTED = PAIRED + (
    ("reject", "off"),
    ("single", "off"),
    ("hold", "off"),
    ("return", "off"),
    ("single", "end"),
    ("exchange", "off"),
    ("exchange", "end"),
)


def sources():
    return original() | source_tree(HERE) | source_tree(HERE.parent / "rua_sighting")


def build(a):
    if (a.task, a.seed, a.count, a.earlier, a.model) != (
        "swap_blocks",
        1,
        14,
        10,
        "27b",
    ):
        raise ValueError("Unregistered mid-transfer study")
    for name in ("Revised", "Midcourse", "Live", "Requests"):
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
        adapter="AgentRevised",
        schema="rua-revised-1",
        suite="held",
        gpu=setting(),
        menu="AgentSense visual menu. During the first confirmed lift only, the entire command may be amended. The old pending action must not be submitted.",
        intervention=dict(
            policy="AgentRevised",
            trigger="After first grip and sustained lift before lateral command admission",
            words=list(CORRECTIONS),
        ),
        scoring=[list(x) for x in EXPECTED],
        control_change="Compare local RGB at contact with every incoming wrist image while monitoring the overview and gripper. Two Qwen text readings receive no pictures during the amendment. Require final site and contact decisions to agree and keep a continuously checked appearance veto throughout the hold. Keep first-lift trigger, withdrawal, placement and contact checks unchanged.",
        analysis="Paired 0 through 6, unseen requests 7 through 13. Layouts 10 through 13 previously untested. Report landing, holding and refusal separately. Keep all attempts and include failures before the first lift.",
    )
    return plan


if __name__ == "__main__":
    register(build)
