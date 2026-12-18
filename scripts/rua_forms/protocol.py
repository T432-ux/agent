"""A common native policy for cluttered pickup and ordered or unordered assembly."""

import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_steady.protocol import sources as original  # noqa: E402
from rua_resident.setting import setting  # noqa: E402
from rua_turns.protocol import build as base  # noqa: E402
from rua_uncover.protocol import register, source_tree  # noqa: E402

GROUPS = {
    ("general_pickup", 2, 2, 2): "pickup-dev",
    ("stack_blocks", 2, 3, 3): "stack-dev",
    ("general_pickup", 1, 4, 0): "pickup-new",
    ("stack_blocks_random", 1, 3, 0): "stack-new",
}


def sources():
    return original() | source_tree(HERE)


def build(a):
    if (a.bench / "XPolicyLab/policy/AgentForms").resolve() != HERE / "AgentForms":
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
        adapter="AgentForms",
        schema="rua-forms-1",
        suite=suite,
        gpu=setting(),
        menu="H,S,P,K,G,X. One visual selector and policy across all tasks. G uses the same constraints as AgentSteady.",
        control_change="H may ask about visibly separate regions. An upright profile requires independent moving-wrist support. S may ask for an unordered set only after abstention, with an unambiguous count. Check a gripper-relative boundary at closure, lift and before lowering.",
        analysis="Unmodified simulator instruction and result. Do not combine development cases, new layouts and uninitialised trials. Retain skipped layouts and report both denominators.",
    )
    return plan


if __name__ == "__main__":
    register(build)
