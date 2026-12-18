"""Controlled replacement of the text layer. Preserve the actual carrying policy."""

import ast
import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from rua_crossing.protocol import (  # noqa: E402
    CORRECTIONS as INITIAL,
    EXPECTED as BASELINE,
    sources as original,
)
from rua_resident.setting import setting  # noqa: E402
from rua_turns.protocol import build as base  # noqa: E402
from rua_uncover.protocol import register, source_tree  # noqa: E402

module = ast.parse((HERE / "AgentClarified/stimuli.py").read_text())
extra, whole = module.body[-2:]
assert extra.targets[0].id == "ADDITIONAL" and whole.targets[0].id == "CORRECTIONS"
assert ast.unparse(whole.value) == "INITIAL + ADDITIONAL"
CORRECTIONS = INITIAL + ast.literal_eval(extra.value)
EXPECTED = BASELINE + (
    ("return", "off"),
    ("return", "off"),
    ("single", "off"),
    ("single", "end"),
    ("exchange", "off"),
    ("exchange", "end"),
    ("hold", "off"),
    ("reject", "off"),
    ("reject", "off"),
    ("reject", "off"),
)


def sources():
    return (
        original()
        | source_tree(HERE)
        | source_tree(HERE.parent / "rua_location")
        | source_tree(HERE.parent / "rua_phrasing")
    )


def build(a):
    if (a.task, a.seed, a.count, a.earlier, a.model) != (
        "swap_blocks",
        2,
        30,
        20,
        "27b",
    ):
        raise ValueError("Unregistered language intervention")
    for name in ("Clarified", "Crossing", "Transit", "Midcourse", "Live", "Requests"):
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
        raise ValueError("Unexpected placement")
    if len(set(plan["layouts"])) != 30 or len(set(CORRECTIONS)) != 20:
        raise ValueError("Unexpected repeated stimuli or layouts")
    plan["sources"].update(sources())
    plan.update(
        adapter="AgentClarified",
        schema="rua-clarified-1",
        suite="held",
        gpu=setting(),
        menu="AgentTransit with an amended language layer during the in-flight hold only.",
        intervention=dict(
            policy="AgentClarified",
            trigger="During first carry, at least 30 mm measured and 34 to 70 percent of planned horizontal progress",
            words=list(CORRECTIONS),
        ),
        scoring=[list(x) for x in EXPECTED],
        control_change="State that the item is in transit in both questions. Veto landing if lateral travel is prohibited or the current location is required. Distinguish ordinal objects from timed instructions and preserve explicit additive prohibitions. Keep the camera, physical checks, command gate and final scorer identical.",
        analysis="Pair all first 20 against AgentCrossing, never count these as new. Final ten change layouts, with six new placement requests, one hold and three refusals including a prior wording that elicited an incorrect approval. Score separately. Retain all stops and failures before the intervention.",
    )
    return plan


if __name__ == "__main__":
    register(build)
