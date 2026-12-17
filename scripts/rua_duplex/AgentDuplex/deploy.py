"""A local language intervention, outside the policy and the benchmark scoring code."""

from hashlib import sha256
import json
import os
from pathlib import Path
from time import monotonic_ns

from XPolicyLab.policy.AgentRUA.deploy import eval_one_episode as original
from .stimulus import present


def eval_one_episode(TASK_ENV, model_client):
    if os.environ.get("EVAL_ENV_TYPE") == "debug":
        return original(TASK_ENV, model_client)
    variant = os.environ["RUA_DIALOGUE"]
    log = Path(os.environ["RUA_RUN"]) / "user.jsonl"

    class UserTurns:
        tick = 0
        source = None
        current = None

        def call(self, method, *args, **kwargs):
            if method != "update_obs":
                return model_client.call(method, *args, **kwargs)
            (packet,) = args
            if self.source is None:
                self.source = packet["instruction"]
            if self.source != packet["instruction"]:
                raise ValueError("Unexpected upstream change")
            words = present(self.source, variant, self.tick)
            if words != self.current:
                row = dict(
                    tick=self.tick,
                    original=self.source,
                    presented=words,
                    frame=sha256(
                        packet["vision"]["cam_head"]["color"].tobytes()
                    ).hexdigest(),
                    when=monotonic_ns(),
                )
                with log.open("a", encoding="utf8") as out:
                    out.write(json.dumps(row, ensure_ascii=False) + "\n")
                self.current = words
            self.tick += 1
            return model_client.call(method, {**packet, "instruction": words}, **kwargs)

    return original(TASK_ENV, UserTurns())
