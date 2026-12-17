"""Local simulation only. The measurement channel never enters a policy packet."""

from hashlib import sha256
import json
import os
from pathlib import Path
from time import monotonic_ns

from XPolicyLab.policy.AgentRUA.deploy import eval_one_episode as original
from XPolicyLab.policy.AgentRequests.deploy import measure
from .stimuli import speak


def eval_one_episode(TASK_ENV, model_client):
    if os.environ.get("EVAL_ENV_TYPE") != "sim":
        raise ValueError("Simulated interventions only")
    out = Path(os.environ["RUA_RUN"]) / "evaluation"
    out.mkdir(exist_ok=True)
    index = len(list(out.glob("episode-*.jsonl")))
    path = out / f"episode-{index:03d}.jsonl"

    class User:
        tick = 0

        def call(self, method, *args, **kwargs):
            if method != "update_obs":
                return model_client.call(method, *args, **kwargs)
            (packet,) = args
            assert set(packet) == {"instruction", "vision", "state"}
            words = speak(index, self.tick)
            sample = measure(TASK_ENV)
            when = monotonic_ns()
            status = model_client.call(
                method, {**packet, "instruction": words}, **kwargs
            )
            row = dict(
                tick=self.tick,
                original=packet["instruction"],
                words=words,
                head=sha256(
                    packet["vision"]["cam_head"]["color"].tobytes()
                ).hexdigest(),
                sent=when,
                received=monotonic_ns(),
                scene=sample,
            )
            fp.write(json.dumps(row, allow_nan=False, ensure_ascii=False) + "\n")
            self.tick += 1
            return status

    with path.open("x", encoding="utf8") as fp:
        original(TASK_ENV, User())
        fp.write(json.dumps(dict(end=measure(TASK_ENV)), allow_nan=False) + "\n")
