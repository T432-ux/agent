"""Simulator-side request delivery, observation hashes and separate physical evidence."""

from hashlib import sha256
import json
import os
from pathlib import Path
from time import monotonic_ns

from XPolicyLab.policy.AgentRUA.deploy import public, validate_action_chunk
from XPolicyLab.policy.AgentRequests.deploy import measure
from .stimuli import FRESH, KNOWN


def run(env, client, words, write):
    client.call("reset")
    seq = 0
    while not env.is_episode_end():
        before = monotonic_ns()
        packet = public(env.get_obs())
        row = dict(
            seq=seq,
            original=packet["instruction"],
            acquired=monotonic_ns(),
            acquisition_start=before,
            scene=measure(env),
            candidate=None,
            head=sha256(packet["vision"]["cam_head"]["color"].tobytes()).hexdigest(),
            committed=None,
        )
        if words is not None:
            packet["instruction"] = words
        row["words"] = packet["instruction"]
        row["sent"] = monotonic_ns()
        status = client.call("update_obs", packet)
        row["received"] = monotonic_ns()
        if not status:
            actions = client.call("get_action")
            validate_action_chunk(actions, env)
            if len(actions) != 1:
                raise ValueError("Require one fresh observation per command")
            row["candidate"] = {k: [float(x) for x in v] for k, v in actions[0].items()}
            row["committed"] = monotonic_ns()
            env.take_action(actions[0])
        row.update(completed=monotonic_ns(), valid=True, generation=0, update=None)
        write(row)
        if status:
            return
        seq += 1


def eval_one_episode(TASK_ENV, model_client):
    if os.environ.get("EVAL_ENV_TYPE") != "sim":
        raise ValueError("Local simulation only")
    folder = Path(os.environ["RUA_RUN"]) / "evaluation"
    folder.mkdir(exist_ok=True)
    index = len(list(folder.glob("episode-*.jsonl")))
    suite = os.environ["RUA_SUITE"]
    with (folder / f"episode-{index:03d}.jsonl").open("x", encoding="utf-8") as stream:

        def write(sample):
            stream.write(json.dumps(sample, allow_nan=False, ensure_ascii=False) + "\n")
            stream.flush()

        if suite == "interrupt":
            from XPolicyLab.policy.AgentRecall.deploy import run as interrupt

            interrupt(TASK_ENV, model_client, index, write)
        else:
            words = {"known": KNOWN, "fresh": FRESH}[suite][index]
            run(TASK_ENV, model_client, words, write)
        write(dict(end=measure(TASK_ENV)))
