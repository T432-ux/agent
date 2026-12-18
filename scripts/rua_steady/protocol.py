"""One frozen operator policy with resident 27B and a separate physical grader."""

import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_guarded.protocol import build as parent, sources as original  # noqa: E402
from rua_resident.setting import setting  # noqa: E402
from rua_stage6.score import SUITES  # noqa: E402
from rua_turns.protocol import build as base  # noqa: E402
from rua_uncover.protocol import register, source_tree  # noqa: E402


def sources():
    saved = original() | source_tree(HERE)
    for mod in ("rua_resident", "rua_spancheck", "rua_horizon"):
        saved.update(source_tree(HERE.parent / mod))
    return saved


def build(a):
    if (a.bench / "XPolicyLab/policy/AgentSteady").resolve() != HERE / "AgentSteady":
        raise ValueError("Wrong deployment")
    if (
        (a.seed, a.count, a.earlier) == (1, 2, 2)
        and a.task == "swap_blocks"
        and a.model == "27b"
    ):
        plan = base(a)
        plan.update(
            suite="pair",
            scoring=[list(k) for k in SUITES["known"][:2]],
            intervention=dict(
                policy="AgentSteady",
                source="AgentGuarded/stimuli.py",
                group="known",
                prefix=2,
            ),
        )
    else:
        plan = parent(a)
        if plan["suite"] != "fresh":
            raise ValueError("Unexpected operator group")
        plan["intervention"]["policy"] = "AgentSteady"
    if (
        "LLAMA_ARG_OVERRIDE_TENSOR" in os.environ
        or os.environ.get("GGML_CUDA_ENABLE_UNIFIED_MEMORY") != "0"
        or "tensor_placement" in plan
    ):
        raise ValueError("Unexpected tensor override")
    plan["sources"].update(sources())
    plan.update(
        adapter="AgentSteady",
        schema="rua-steady-1",
        gpu=setting(),
        menu="H,S,P,K,G,X. Same initial visual menu. G checks visible options, protected roles and contact schedules, then independently checks the end of a proposed two-step plan.",
        control_change="The same pre-lift fallback, fixed-order handling of mathematically equal paths only for free order. For uncertain button restoration, collect at most four extra observations after a verified single contact, without pressing again.",
        analysis="Report independent physical effects, declaration and original native success separately. Never combine controls with new placements or rejection trials.",
    )
    return plan


if __name__ == "__main__":
    register(build)
