"""Run a local simulated operator thread alongside the synchronous model RPC.

Only the current public observation is sent. The timer, next request, physical
measurements, and dispatch journal stay on the simulator side.
"""

from hashlib import sha256
import json
import os
from pathlib import Path
from threading import Timer
from time import monotonic_ns

from XPolicyLab.policy.AgentRUA.deploy import public, validate_action_chunk
from XPolicyLab.policy.AgentRequests.deploy import measure
from XPolicyLab.policy.AgentRequests.stimuli import CASES
from XPolicyLab.policy.AgentPending.gate import InputGate, hands_open
from XPolicyLab.policy.AgentPending.stimuli import TRIALS, DELAY_SECONDS


def change(gate, words, journal, marker):
    entered = monotonic_ns()
    generation, accepted = gate.publish(words)
    # Single outstanding RPC in this fresh run directory. The policy can see
    # a cancellation bit, never the next instruction or any evaluation data.
    marker.touch(exist_ok=False)
    journal.update(
        entered=entered,
        accepted=accepted,
        notified=monotonic_ns(),
        generation=generation,
        words=words,
    )


def run(env, client, index, write):
    marker = Path(os.environ["RUA_RUN"]) / "review.revoked"
    if marker.exists():
        raise RuntimeError("Stale revocation before simulated episode")
    trigger, replacement = TRIALS[index]
    revised = None if replacement == 9 else CASES[replacement]
    gate = None
    is_open = True
    count = 0
    client.call("reset")
    while not env.is_episode_end():
        packet = public(env.get_obs())
        if gate is None:
            gate = InputGate(packet["instruction"])
        ticket, words = gate.begin()
        packet["instruction"] = words
        is_open = is_open and hands_open(packet["state"])
        sample = dict(
            seq=count,
            generation=ticket[1],
            head=sha256(packet["vision"]["cam_head"]["color"].tobytes()).hexdigest(),
            scene=measure(env),
            words=words,
            update=None,
            committed=None,
            candidate=None,
        )
        timer = None
        if count == trigger:
            sample["update"] = {}
            timer = Timer(
                DELAY_SECONDS, change, args=(gate, revised, sample["update"], marker)
            )
            sample["scheduled"] = monotonic_ns()
            timer.start()
        sample["sent"] = monotonic_ns()
        try:
            status = client.call("update_obs", packet)
            sample["received"] = monotonic_ns()
            if not status:
                actions = client.call("get_action")
                validate_action_chunk(actions, env)
                if len(actions) != 1:
                    raise ValueError("One observed step at a time")
                sample["candidate"] = {
                    k: [float(v) for v in values] for k, values in actions[0].items()
                }
        finally:
            if timer:
                timer.join()
                if not sample["update"]:
                    raise RuntimeError("The operator input was lost")
                marker.unlink()
                sample["update"]["cleared"] = monotonic_ns()

        def dispatch():
            if not status:
                sample["committed"] = monotonic_ns()
                env.take_action(actions[0])

        valid = gate.deliver(ticket, dispatch)
        sample.update(valid=valid, completed=monotonic_ns())
        write(sample)
        count += 1
        if not valid:
            # A fresh controller can start only in the pre-contact, open-hand condition.
            # Drop the response entirely, including any stale terminal status.
            if not is_open or revised is None:
                return
            client.call("reset")
        elif status:
            return
        else:
            is_open = is_open and hands_open(actions[0])


def eval_one_episode(TASK_ENV, model_client):
    if os.environ.get("EVAL_ENV_TYPE") != "sim":
        raise ValueError("Pending-input tests are local simulation only")
    folder = Path(os.environ["RUA_RUN"]) / "evaluation"
    folder.mkdir(exist_ok=True)
    index = len(list(folder.glob("episode-*.jsonl")))
    with (folder / f"episode-{index:03d}.jsonl").open("x", encoding="utf-8") as f:

        def write(entry):
            f.write(json.dumps(entry, ensure_ascii=False, allow_nan=False) + "\n")
            f.flush()

        run(TASK_ENV, model_client, index, write)
        write(dict(end=measure(TASK_ENV)))
