"""Paired AgentLive run, changing only the model's explicit tensor placement."""

import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_live.protocol import build as parent, sources as original  # noqa: E402
from rua_uncover.protocol import register, source_tree  # noqa: E402
from rua_resident.setting import setting  # noqa: E402


def sources():
    return original() | source_tree(HERE) | source_tree(HERE.parent / "rua_resident")


def build(a):
    plan = parent(a)
    if (
        "LLAMA_ARG_OVERRIDE_TENSOR" in os.environ
        or os.environ.get("GGML_CUDA_ENABLE_UNIFIED_MEMORY") != "0"
        or "tensor_placement" in plan
    ):
        raise ValueError("Unexpected CPU override or managed memory")
    plan["sources"].update(sources())
    plan.update(schema="rua-live-gpu-1", gpu=setting())
    return plan


if __name__ == "__main__":
    register(build)
