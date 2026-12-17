"""Change one simulated gripper request stream outside the policy process."""

import json
import os
from pathlib import Path

from XPolicyLab.policy.AgentRUA.deploy import eval_one_episode as original
from .stimulus import Lag


def eval_one_episode(TASK_ENV, model_client):
    if os.environ.get("EVAL_ENV_TYPE") == "debug":
        return original(TASK_ENV, model_client)
    if os.environ["EVAL_ENV_TYPE"] != "sim":
        raise RuntimeError("Simulator adapter only")
    mode = os.environ["RUA_PINCH"]
    intervention = Lag(mode)
    root = Path(os.environ["RUA_RUN"]) / "applied"
    root.mkdir(exist_ok=True)
    trace = root / f"{len(list(root.glob('*.jsonl'))):03d}.jsonl"

    class Actuator:
        tick = 0

        def call(self, method, *args, **kwargs):
            reply = model_client.call(method, *args, **kwargs)
            if method != "get_action":
                return reply
            (requested,) = reply
            action, key = intervention.apply(requested)
            log.write(
                json.dumps(
                    dict(
                        tick=self.tick,
                        changed=key,
                        action={k: list(map(float, v)) for k, v in action.items()},
                    ),
                    allow_nan=False,
                )
                + "\n"
            )
            log.flush()
            self.tick += 1
            return [action]

    with trace.open("x", encoding="utf8") as log:
        return original(TASK_ENV, Actuator())
