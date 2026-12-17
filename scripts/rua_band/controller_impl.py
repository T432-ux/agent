"""A fixed decision interval to isolate an additional contact capability.

The existing desk, product and rim controllers share this process for one
physical trial at a time. Temporary bindings are confined to this test
harness. They never replace any simulator, camera, scorer or actuator.
"""

from contextlib import ExitStack
from functools import partial
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import patch

import cycle
import paired_control
import resolve
from rua_desk import point
from rua_palette.controls import packet
from rua_runs import line
from servo import Refusal

from .census import scan
from .motion import perform

TICKS = 5
ARMS = ("desk", "extra")


def signature(body):
    return sha256(line(body)[:-1]).hexdigest()


class Delivery:
    """Deliver the compact, complete response after the same number of holds."""

    def __init__(self, counter, max_workers):
        if max_workers != 1:
            raise ValueError("Solo actor expected")
        self.counter = counter

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def submit(self, call, *args):
        self.stamp = self.counter() + TICKS
        self.value = call(*args)
        return self

    def done(self):
        return self.counter() >= self.stamp

    def result(self):
        if self.counter() != self.stamp:
            raise ValueError("Incorrect decision time")
        return self.value


def valid(reply, key):
    if (
        reply["request_sha256"] != key
        or not isinstance(reply["text"], str)
        or not (reply["sent"] <= reply["first"] <= reply["end"])
        or min(reply["input_tokens"], reply["output_tokens"]) <= 0
    ):
        raise ValueError("Unmatched model response")
    return reply


def play(mode, words, profile, alias, state, photo, advance, ask):
    if mode not in ARMS:
        raise ValueError("Unknown arm")
    ticks = 0
    snapshots = []
    requests = []
    extras = {}
    fallback = point.expose
    paired = paired_control.decide

    def select(f, h, request, p, blocked):
        nonlocal extras
        other = photo("survey")
        lifted, views = scan(f, other, h)
        captured = dict(
            hi=f.fingerprint,
            lo=other.fingerprint,
            hand=h.tolist(),
            step=f.step,
            event=lifted,
        )
        context = dict(view=captured, extra=False, layout_refusal=None)
        snapshots.append(context)
        extras = {}
        if views is None:
            return fallback(f, h, request, p, blocked)
        ordinary, extended, added, _ = views
        if mode == "extra" and added:
            try:
                data = packet(f, extended, request, p, "desk", rejected=blocked)
            except Refusal as exc:
                context["layout_refusal"] = str(exc)
            else:
                context["extra"] = True
                extras = added
                return extended, None, data
        return ordinary, None, packet(f, ordinary, request, p, "desk", rejected=blocked)

    def complete(body, name):
        if name != profile:
            raise ValueError("Unexpected policy")
        request = dict(body, model=alias)
        key = signature(request)
        reply = valid(ask(request), key)
        requests.append(dict(tick=ticks, key=key, reply=reply))
        return reply.copy()

    def tick(u, phase):
        nonlocal ticks
        value = advance(u, phase)
        ticks += 1
        return value

    with ExitStack() as stack:

        def install(module, key, value):
            stack.enter_context(patch.object(module, key, value))

        install(point, "expose", select)
        install(point, "execute", lambda *args: perform(extras, *args))
        for module in (point, paired_control, cycle):
            install(module, "ThreadPoolExecutor", partial(Delivery, lambda: ticks))
            install(module, "wait", lambda *args, **kwargs: SimpleNamespace(done=()))
        install(point, "complete", complete)
        install(resolve, "complete", complete)
        install(paired_control, "decide", partial(paired, infer=complete))
        result = point.play(words, profile, state, photo, tick)
    return dict(policy=result, views=snapshots, requests=requests, ticks=ticks)
