"""Freeze a shared controller and declare which earlier placements were inspected."""

import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_peers.protocol import sources as original  # noqa: E402
from rua_resident.setting import setting  # noqa: E402
from rua_stage6.score import SUITES  # noqa: E402
from rua_turns.protocol import build as base  # noqa: E402
from rua_uncover.protocol import register, source_tree  # noqa: E402

GROUPS = {
    ("stack_blocks", 2, 8, 6): "stack",
    ("stack_blocks_random", 1, 5, 3): "clutter",
    ("stack_blocks_random", 2, 5, 3): "patterns",
    ("general_pickup", 1, 6, 4): "pickup",
    ("swap_blocks", 0, 11, 11): "fresh",
}


def sources():
    files = original() | source_tree(HERE)
    for mod in ("rua_terms", "rua_contract", "rua_grounding", "rua_facets"):
        files.update(source_tree(HERE.parent / mod))
    return files


def build(a):
    for part in ("Sense", "Guarded", "Forms"):
        if (a.bench / ("XPolicyLab/policy/Agent" + part)).resolve() != HERE.parent / (
            "rua_" + part.lower()
        ) / ("Agent" + part):
            raise ValueError("Wrong local deployment")
    suite = GROUPS[(a.task, a.seed, a.count, a.earlier)]
    plan = base(a)
    if (
        a.model != "27b"
        or "LLAMA_ARG_OVERRIDE_TENSOR" in os.environ
        or os.environ.get("GGML_CUDA_ENABLE_UNIFIED_MEMORY") != "0"
        or "tensor_placement" in plan
    ):
        raise ValueError("Unexpected model or tensor placement")
    if suite == "fresh":
        plan.update(
            scoring=[list(k) for k in SUITES[suite]],
            intervention=dict(
                policy="AgentSense", source="AgentGuarded/stimuli.py", group=suite
            ),
        )
    plan["sources"].update(sources())
    plan.update(
        adapter="AgentSense",
        schema="rua-sense-1",
        suite=suite,
        gpu=setting(),
        menu="One visual policy, H,S,P,K,G,X. Re-check physical coverage, explicit end instructions and original site names. Unsupported motion vetoes cannot create a transfer.",
        control_change="S measures contours, table context and scale. Full-image region proposals in dense scenes must fit an independent projected silhouette. Check finger clearance near visible peers and wrist edges or gripper-relative texture under observation. H may request a foreground location, but needs region confirmation plus stereo. G may verify a partially hidden occupied pad from arcs in successive frames.",
        analysis="Report native results for original requests and independently measured operator outcomes separately. Report earlier and first-seen layouts separately. No substitutions for uninitialised layouts.",
    )
    return plan


if __name__ == "__main__":
    register(build)
