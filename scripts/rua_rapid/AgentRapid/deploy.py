"""External operator. All simulator calls stay on the main evaluation thread."""

from hashlib import sha256
import json
import os
from pathlib import Path
from threading import Thread
from time import monotonic_ns

from XPolicyLab.policy.AgentRUA.deploy import public, validate_action_chunk
from XPolicyLab.policy.AgentRequests.deploy import measure
from XPolicyLab.policy.AgentRequests.stimuli import CASES
from XPolicyLab.policy.AgentPending.stimuli import TRIALS
from XPolicyLab.policy.AgentPending.gate import hands_open
from XPolicyLab.policy.AgentLive.deploy import Exchange


def run(env, client, index, write, root):
    trigger, destination = TRIALS[index]
    role = "plan" if trigger else "select"
    replacement = CASES[destination] if destination != 9 else None
    offset = len(list(root.glob("[0-9][0-9][0-9]")))
    source = root / f"{offset:03d}"
    cue = source / ("asked-" + role)
    if source.exists():
        raise RuntimeError("Stale episode directory")
    exchange = Exchange()
    count = generation = 0
    clear = True
    observed = None
    submitted = None
    speaker = None
    client.call("reset")
    try:
        while not env.is_episode_end():
            packet = public(env.get_obs())
            acquired = monotonic_ns()
            if not generation and exchange.updated():
                observed = monotonic_ns()
                if replacement is None or not clear or not hands_open(packet["state"]):
                    break
                client.call("reset")
                generation = 1
            if generation:
                packet["instruction"] = replacement
            if not generation:
                clear = clear and hands_open(packet["state"])
            message = dict(
                seq=count,
                generation=generation,
                acquired=acquired,
                words=packet["instruction"],
                scene=measure(env),
                candidate=None,
                committed=None,
                applied=None,
                head=sha256(
                    packet["vision"]["cam_head"]["color"].tobytes()
                ).hexdigest(),
            )
            message["sent"] = monotonic_ns()
            status = client.call("update_obs", packet)
            message["received"] = monotonic_ns()
            actions = None
            if not status:
                actions = client.call("get_action")
                validate_action_chunk(actions, env)
                if len(actions) != 1:
                    raise ValueError("One command per sample")
                message["candidate"] = {
                    k: [float(x) for x in v] for k, v in actions[0].items()
                }
            if submitted is None and cue.is_file():
                submitted = count
            if submitted is not None and count == submitted + 2:
                scheduled = monotonic_ns()
                speaker = Thread(
                    target=exchange.publish,
                    args=(replacement, source / "revoked", scheduled),
                )
                speaker.start()
                speaker.join()
                if not exchange.updated():
                    raise RuntimeError("Scheduled operator event lost")
            exchange.submit(message, env, actions)
            message["completed"] = monotonic_ns()
            write(message)
            count += 1
            if message["valid"] and status:
                break
            if not generation and message["committed"] is not None:
                clear = clear and hands_open(actions[0])
    finally:
        if speaker is not None:
            speaker.join()
            if not exchange.updated():
                raise RuntimeError("Scheduled operator event lost")
    write(dict(end=measure(env), change=exchange.change, observed=observed, role=role))


def eval_one_episode(TASK_ENV, model_client):
    if (
        os.environ.get("EVAL_ENV_TYPE") != "sim"
        or os.environ.get("RUA_SUITE") != "rapid"
    ):
        raise ValueError("Local simulation only")
    root = Path(os.environ["RUA_RUN"])
    out = root / "evaluation"
    out.mkdir(exist_ok=True)
    index = len(list(out.glob("episode-*.jsonl")))
    with (out / f"episode-{index:03d}.jsonl").open("x", encoding="utf-8") as fp:

        def write(row):
            fp.write(json.dumps(row, allow_nan=False, ensure_ascii=False) + "\n")
            fp.flush()

        run(TASK_ENV, model_client, index, write, root)
