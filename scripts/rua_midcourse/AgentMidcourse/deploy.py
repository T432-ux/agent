"""Announce the change after an actual lift and before admitting the next command."""

from hashlib import sha256
import json
import os
from pathlib import Path
from threading import Thread
from time import monotonic_ns

from XPolicyLab.policy.AgentRUA.deploy import public, validate_action_chunk
from XPolicyLab.policy.AgentRequests.deploy import measure
from XPolicyLab.policy.AgentLive.deploy import Exchange
from .stimuli import CORRECTIONS


def run(env, client, index, write, root):
    client.call("reset")
    inbox = root / f"{index:03d}"
    if inbox.exists():
        raise RuntimeError("Conflicting episode")
    exchange = Exchange()
    count = 0
    observed = None
    while not env.is_episode_end():
        before = monotonic_ns()
        packet = public(env.get_obs())
        acquired = monotonic_ns()
        generation = int(exchange.updated())
        original = packet["instruction"]
        if generation:
            if observed is None:
                observed = monotonic_ns()
            packet["instruction"] = CORRECTIONS[index]
        message = dict(
            seq=count,
            generation=generation,
            acquisition_start=before,
            acquired=acquired,
            words=packet["instruction"],
            original=original,
            scene=measure(env),
            candidate=None,
            committed=None,
            applied=None,
            head=sha256(packet["vision"]["cam_head"]["color"].tobytes()).hexdigest(),
        )
        message["sent"] = monotonic_ns()
        status = client.call("update_obs", packet)
        message["received"] = monotonic_ns()
        actions = None
        if not status:
            actions = client.call("get_action")
            validate_action_chunk(actions, env)
            if len(actions) != 1:
                raise ValueError("Exactly one proposed command per observation")
            message["candidate"] = {
                k: [float(x) for x in v] for k, v in actions[0].items()
            }
        if not generation and (inbox / "held").is_file():
            speaker = Thread(
                target=exchange.publish,
                args=(CORRECTIONS[index], inbox / "notified", monotonic_ns()),
            )
            speaker.start()
            speaker.join()
            if not exchange.updated():
                raise RuntimeError("Operator event lost")
        exchange.submit(message, env, actions)
        message["completed"] = monotonic_ns()
        write(message)
        count += 1
        if message["valid"] and status:
            break
    write(dict(end=measure(env), change=exchange.change, observed=observed))


def eval_one_episode(TASK_ENV, model_client):
    if (
        os.environ.get("EVAL_ENV_TYPE") != "sim"
        or os.environ.get("RUA_SUITE") != "midcourse"
    ):
        raise ValueError("Local simulated correction only")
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
