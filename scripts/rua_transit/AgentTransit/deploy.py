"""Same operator and single-command gate as the matched pre-travel condition."""

import json
import os
from pathlib import Path

from XPolicyLab.policy.AgentMidcourse.deploy import run


def eval_one_episode(TASK_ENV, model_client):
    if (
        os.environ.get("EVAL_ENV_TYPE") != "sim"
        or os.environ.get("RUA_SUITE") != "transit"
    ):
        raise ValueError("Isolated simulation only")
    root = Path(os.environ["RUA_RUN"])
    out = root / "evaluation"
    out.mkdir(exist_ok=True)
    index = len(list(out.glob("episode-*.jsonl")))
    with (out / f"episode-{index:03d}.jsonl").open("x") as log:

        def write(row):
            print(
                json.dumps(row, allow_nan=False, ensure_ascii=False),
                file=log,
                flush=True,
            )

        run(TASK_ENV, model_client, index, write, root)
