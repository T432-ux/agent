"""Local simulation only. The measurement channel never enters a policy packet."""

from hashlib import sha256
import json
import os
from pathlib import Path
from time import monotonic_ns

from XPolicyLab.policy.AgentRUA.deploy import eval_one_episode as original
from .stimuli import speak


def measure(env):
    # Read-only evaluation channel. No stateful reward queries, label-based
    # policy requests, writes to the simulation, or changes to its scorer.
    parser = env.reward_manager.func_parser

    def xyz(label):
        pos, _ = parser.get_label_pose(label)
        return [float(x) for x in pos[0]]

    args = dict(env_idx=0, label="button0", tag="press")
    return dict(
        objects=[xyz("target0"), xyz("target1")],
        pads=[xyz("mat0"), xyz("mat1"), xyz("mat2")],
        down=bool(parser.is_joint_position_below_ratio(dict(args, percentage=0.5))),
        up=bool(parser.is_joint_position_above_ratio(dict(args, percentage=0.9))),
    )


def eval_one_episode(TASK_ENV, model_client):
    if os.environ.get("EVAL_ENV_TYPE") != "sim":
        return original(TASK_ENV, model_client)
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
