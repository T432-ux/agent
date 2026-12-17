"""One desk for horizontal pickup, upright placement and sloped placement."""

from contextlib import ExitStack
from functools import partial
from types import SimpleNamespace
from unittest.mock import patch

import cycle
import paired_control
import resolve
from controller import MEASUREMENT_FAILURES
from rua_desk import point
from rua_palette import controls
from rua_band.controller_impl import Delivery, signature, valid
from servo import Refusal

from .scan import measure
from .transport import dispatch

MODES = ("desk", "near", "slope")
normal = controls.affordances


def menu(items, level):
    tilted = [k for k, v in items.items() if v.form == "incline"]
    original = {k: v for k, v in items.items() if k not in tilted}
    choices = normal(original, level)
    if tilted:
        sources, targets = controls.candidates(original, level)["place"]
        if sources:
            choices["place"] = (sources, targets + tilted)
    return choices


def display(f, scene, request, profile, blocked):
    if all(p.form != "incline" for p in scene.items.values()):
        return controls.packet(f, scene, request, profile, "desk", rejected=blocked)
    with (
        patch.dict(controls.LABEL, incline="sloped support"),
        patch.dict(
            controls.EXPLAIN,
            place="put item on support. On a sloped support a slender body is laid along the incline",
        ),
        patch.object(controls, "affordances", menu),
    ):
        return controls.packet(f, scene, request, profile, "desk", rejected=blocked)


def play(mode, words, profile, alias, state, photo, advance, ask):
    if mode not in MODES:
        raise ValueError("Unknown comparison")
    ticks = 0
    requests = []
    views = []
    choices = None
    fallback = point.expose
    picker = paired_control.decide

    def expose(f, q, req, p, blocked):
        nonlocal choices
        other = photo("survey")
        reason = None
        try:
            choices = measure(f, other, q)
        except ValueError as e:
            if not isinstance(e, Refusal) and str(e) not in MEASUREMENT_FAILURES:
                raise
            choices = None
            reason = str(e)
        event = dict(
            hi=f.fingerprint,
            lo=other.fingerprint,
            step=f.step,
            hand=q.tolist(),
            reason=reason,
            options=choices.dump() if choices else None,
        )
        log = dict(view=event, shown=False, refused=None)
        views.append(log)
        if choices is not None and mode == "slope" and choices.tilted:
            try:
                pair = display(f, choices.expanded, req, p, blocked)
            except Refusal as err:
                log["refused"] = str(err)
            else:
                log["shown"] = True
                return choices.expanded, None, pair
        return fallback(f, q, req, p, blocked)

    def answer(query, name):
        if name != profile:
            raise ValueError("Different actor")
        packet = dict(query, model=alias)
        key = signature(packet)
        reply = valid(ask(packet), key)
        requests.append(dict(tick=ticks, key=key, reply=reply))
        return reply.copy()

    def step(value, phase):
        nonlocal ticks
        output = advance(value, phase)
        ticks += 1
        return output

    with ExitStack() as session:

        def install(module, name, value):
            session.enter_context(patch.object(module, name, value))

        for module in (point, paired_control, cycle):
            install(module, "ThreadPoolExecutor", partial(Delivery, lambda: ticks))
            install(module, "wait", lambda *a, **k: SimpleNamespace(done=()))
        install(point, "expose", expose)
        install(point, "affordances", menu)
        install(point, "execute", lambda *args: dispatch(mode, choices, *args))
        install(point, "complete", answer)
        install(resolve, "complete", answer)
        install(paired_control, "decide", partial(picker, infer=answer))
        policy = point.play(words, profile, state, photo, step)
    return dict(policy=policy, requests=requests, views=views, ticks=ticks)
