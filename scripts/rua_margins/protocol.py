"""Freeze support order, boundary checks and observed three-dimensional cross sections."""

import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_sense.protocol import sources as original  # noqa: E402
from rua_resident.setting import setting  # noqa: E402
from rua_turns.protocol import build as base  # noqa: E402
from rua_uncover.protocol import register, source_tree  # noqa: E402

GROUPS = {
    ("stack_blocks_random", 2, 7, 5): "patterns",
    ("stack_blocks_random", 0, 4, 0): "first",
    ("general_pickup", 1, 8, 6): "pickup",
}


def sources():
    return original() | source_tree(HERE)


def build(a):
    if (a.bench / "XPolicyLab/policy/AgentMargins").resolve() != HERE / "AgentMargins":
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
        adapter="AgentMargins",
        schema="rua-margins-1",
        suite=suite,
        gpu=setting(),
        menu="AgentSense H,S,P,K,G,X. Require stereo support for extended and vertical shapes. Additional localized membership check for unordered stacks only.",
        control_change="S requires joint evidence from opposing boundaries, closure width and a negative high reference. Prefer a feasible unordered support with fewer regrips and lower final tilt. H tests continuous material across multiple sections or a vertical taper with an independent silhouette. No names or task labels in the geometry.",
        analysis="Original simulator results only. Report the paired development portion separately. Do not substitute other trials for missing observations.",
    )
    return plan


if __name__ == "__main__":
    register(build)
