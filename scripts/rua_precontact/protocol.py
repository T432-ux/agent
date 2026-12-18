"""Freeze support order, boundary checks and observed three-dimensional cross sections."""

import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_margins.protocol import sources as original  # noqa: E402
from rua_resident.setting import setting  # noqa: E402
from rua_turns.protocol import build as base  # noqa: E402
from rua_uncover.protocol import register, source_tree  # noqa: E402

GROUPS = {("stack_blocks_random", 0, 7, 4): "clutter"}


def sources():
    return original() | source_tree(HERE) | source_tree(HERE.parent / "rua_vantage")


def build(a):
    if (
        a.bench / "XPolicyLab/policy/AgentPrecontact"
    ).resolve() != HERE / "AgentPrecontact":
        raise ValueError("Wrong deployment")
    suite = GROUPS[(a.task, a.seed, a.count, a.earlier)]
    plan = base(a)
    if (
        a.model != "27b"
        or "LLAMA_ARG_OVERRIDE_TENSOR" in os.environ
        or os.environ.get("GGML_CUDA_ENABLE_UNIFIED_MEMORY") != "0"
        or "tensor_placement" in plan
    ):
        raise ValueError("Unexpected model or tensor placement")
    plan["sources"].update(sources())
    plan.update(
        adapter="AgentPrecontact",
        schema="rua-precontact-1",
        suite=suite,
        gpu=setting(),
        menu="AgentMargins H,S,P,K,G,X. Require a separate, pre-contact wrist silhouette for any intended stack member, including handoffs.",
        control_change="Recheck anomalous inventory scales against independently observed outlines. Never descend unless the open wrist sees at least three long sides at the predicted support. Permit one geometrically tested change of view if the original landing is occluded and no move towards it has started. Verify wrist boundaries before and after moving.",
        analysis="Original simulator outcomes. First four placements used for development, subsequent placements untested. Count stops, including before contact. No alternate layouts.",
    )
    return plan


if __name__ == "__main__":
    register(build)
