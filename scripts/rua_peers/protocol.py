"""Repeat three fixed development layouts and then evaluate unseen placements."""

import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_forms.protocol import sources as original  # noqa: E402
from rua_resident.setting import setting  # noqa: E402
from rua_turns.protocol import build as base  # noqa: E402
from rua_uncover.protocol import register, source_tree  # noqa: E402

GROUPS = {
    ("stack_blocks", 2, 6, 3): "stack",
    ("stack_blocks_random", 2, 3, 0): "random",
}


def sources():
    return original() | source_tree(HERE)


def build(a):
    if (a.bench / "XPolicyLab/policy/AgentPeers").resolve() != HERE / "AgentPeers":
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
        adapter="AgentPeers",
        schema="rua-peers-1",
        suite=suite,
        gpu=setting(),
        menu="H,S,P,K,G,X. AgentForms with additional measured outline proposals before model selection in S.",
        control_change="If multiple strong contours agree in size, refit uncertain gradient components at matching scale, then release scale for final refinement. Require at least three converging starts and strong silhouette evidence. No instruction, expected count or ground truth in detector.",
        analysis="Original simulator terminal score. Report earlier and new layouts separately, including uninitialised trials. Random layouts test the same stacking intent.",
    )
    return plan


if __name__ == "__main__":
    register(build)
