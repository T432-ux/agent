"""Repeat a visual control with the release's original shared material template."""

import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from rua_dojo.fetch_assets import valid, PREFIX  # noqa: E402
from rua_restored.materials import FILE, PIN, template, check  # noqa: E402
from rua_precontact.protocol import sources as original  # noqa: E402
from rua_resident.setting import setting  # noqa: E402
from rua_turns.protocol import build as base  # noqa: E402
from rua_uncover.protocol import register, source_tree  # noqa: E402

GROUPS = {("stack_blocks_random", 0, 10, 7): "clutter"}


def sources():
    return original() | source_tree(HERE)


def build(a):
    if (
        a.bench / "XPolicyLab/policy/AgentPrecontact"
    ).resolve() != HERE.parent / "rua_precontact/AgentPrecontact":
        raise ValueError("Unexpected deployment")
    label = GROUPS[(a.task, a.seed, a.count, a.earlier)]
    if not valid(a.bench / FILE, PIN):
        raise ValueError("Verify the pinned transitive material first")
    plan = base(a)
    if (
        a.model != "27b"
        or "LLAMA_ARG_OVERRIDE_TENSOR" in os.environ
        or os.environ.get("GGML_CUDA_ENABLE_UNIFIED_MEMORY") != "0"
        or "tensor_placement" in plan
    ):
        raise ValueError("Unexpected placement")
    refs = [
        check(a.bench, PREFIX + f"{a.seed}/{a.task}_{i}.json", digest)
        for i, digest in enumerate(plan["layouts"])
    ]
    assert all(v["table"]["modules"] for v in refs)
    plan["sources"].update(sources())
    plan.update(
        adapter="AgentPrecontact",
        schema="rua-restored-1",
        suite=label,
        gpu=setting(),
        material_template=template(),
        material_references=refs,
        menu="Original AgentPrecontact. No changes to policy, camera processing, prompts, action or terminal result.",
        control_change="Resolve the shared MDL dependency from the same release. Keep the original official asset bytes and report diagnostics separately.",
        analysis="Layouts 0 through 6 previously seen with missing transitive template. Check all seven independently. Layouts 7 through 9 first tested. Do not replace any original results or combine denominators. Compare aligned policy images and per-layout native outcomes.",
    )
    return plan


if __name__ == "__main__":
    register(build)
