"""A generic lateral contact skill, using only calibrated images and joint state."""

from hashlib import sha256
from time import monotonic_ns

import numpy as np

from control import limit
from world import HOME
from rua_slide.geometry import measure, register, Uncertain
from rua_slide.plan import STEP, OPENING, center, model_based

MODES = ("center", "repeat", "preview", "feedback")
HORIZON = 420
MAX_PUSHES = 5


def stroke(s):
    return dict(
        start=s.start.tolist(), end=s.end.tolist(), ticks=s.ticks, yaw=float(s.yaw)
    )


def path(current, s):
    """Commands are issued in the same seven-axis format as the manual buttons."""
    q = np.array(current)
    high = 0.076
    low = 0.0235

    def go(xy, z, stage, settle=2):
        nonlocal q
        tgt = np.array([*xy, z, 0, 0, s.yaw, OPENING])
        while not np.array_equal(q, tgt):
            q = limit(q, tgt)
            yield q.copy(), stage
        for _ in range(settle):
            yield q.copy(), stage

    yield from go(s.start, high, "hover")
    yield from go(s.start, low, "lower")
    for i in range(s.ticks):
        yield from go(s.start + (i + 1) * STEP * s.unit, low, "push", 0)
    yield from go(s.end, low, "pause", 1)
    yield from go(s.end - 0.018 * s.unit, low, "separate", 1)
    yield from go(s.end - 0.018 * s.unit, high, "raise", 0)
    yield from go(HOME[:2], high, "look", 2)


def fingerprint(view):
    return sha256(b"".join(np.ascontiguousarray(a).tobytes() for a in view)).hexdigest()


def execute(mode, camera, state, advance):
    if mode not in MODES:
        raise ValueError(mode)
    budget = MAX_PUSHES if mode in ("repeat", "feedback") else 1
    trace = []
    q = state().copy()
    consumed = 0
    mark = None
    status = "budget"
    detail = ""
    try:
        for i in range(budget + 1):
            now = monotonic_ns()
            view = camera()
            item, target, h = measure(view, need_mark=mark is None)
            if mark is None:
                mark = target
            residual = register(item, mark)
            entry = dict(
                tick=consumed,
                shot=fingerprint(view),
                center=item.center.tolist(),
                goal=mark.center.tolist(),
                height=h,
                area=item.area,
                turn=residual.turn,
                gap=residual.gap.tolist(),
                mismatch=residual.mismatch,
                view_ms=round((monotonic_ns() - now) / 1e6, 3),
            )
            trace.append(entry)
            if residual.close():
                status = "aligned"
                break
            if i == budget:
                break
            s, meta = (
                center(item, residual)
                if mode in ("center", "repeat")
                else model_based(item, residual, h)
            )
            actions = list(path(q, s))
            if consumed + len(actions) + 24 > HORIZON:
                break
            entry.update(plan=stroke(s), estimate=meta)
            for target, phase in actions:
                advance(target, phase)
                q = target
                consumed += 1
    except Uncertain as exc:
        status = "uncertain"
        detail = str(exc)
    while not np.array_equal(q, HOME):
        q = limit(q, HOME)
        advance(q, "home")
        consumed += 1
    for _ in range(6):
        advance(q, "settle")
        consumed += 1
    if consumed > HORIZON:
        raise RuntimeError("Simulation limit exceeded")
    return dict(status=status, reason=detail, observations=trace, steps=consumed)
