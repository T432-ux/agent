"""Two asynchronous pushing policies that differ only in the right to revoke."""

from time import monotonic_ns
import numpy as np

from control import limit
from world import HOME
from rua_slide.geometry import measure, register, Uncertain
from rua_slide.plan import model_based
from rua_slide.policy import path, stroke, HORIZON, MAX_PUSHES
from rua_moving.watch import Reference

MODES = ("stroke", "watch")
MAX_PLANS = 8
RETURN_ALLOWANCE = 27


def plan(part, error, h):
    start = monotonic_ns()
    try:
        command, stats = model_based(part, error, h)
        info = dict(plan=stroke(command), estimate=stats)
    except Uncertain as exc:
        command, info = None, dict(refusal=str(exc))
    return command, info | dict(started=start, ready=monotonic_ns())


def to_home(q):
    while not np.array_equal(q, HOME):
        q = limit(q, HOME)
        yield q.copy()


def program(mode, first, hand, submit, records, *, arrivals=None):
    """Coroutine. Each new observation can affect the next command.

    Offline replay supplies the poll index of each completed calculation.
    No episode, condition, object ID, simulator or scene state enters here.
    """
    if mode not in MODES:
        raise ValueError(mode)
    visual = first
    t = 0
    q = np.array(hand)
    status = "budget"
    reason = ""
    target = None
    contacts = 0
    try:
        while t < HORIZON - RETURN_ALLOWANCE:
            part, mark, h = measure(visual, need_mark=target is None)
            if target is None:
                target = mark
            error = register(part, target)
            item = dict(
                tick=t,
                center=part.center.tolist(),
                turn=error.turn,
                gap=error.gap.tolist(),
                goal=target.center.tolist(),
                height=h,
                submitted=None,
                due=None,
                revoke=None,
                descent=None,
                polls=[],
                revoked_ns=None,
            )
            records.append(item)
            if error.close():
                status = "aligned"
                break
            if contacts == MAX_PUSHES or len(records) > MAX_PLANS:
                break
            ref = Reference.capture(visual, h)
            item["submitted"] = monotonic_ns()
            work = submit(plan, part, error, h)
            revoked = False
            # Even a fast completion needs another frame before acceptance.
            while True:
                t += 1
                visual = yield q.copy(), "wait", None
                check = ref.compare(visual)
                item["polls"].append(check)
                if mode == "watch" and check["changed"] and not revoked:
                    item["revoke"] = t
                    item["revoked_ns"] = monotonic_ns()
                    revoked = True
                    item["conflict"] = check
                finished = (
                    t == arrivals[len(records) - 1]
                    if arrivals is not None
                    else work.done()
                )
                if finished or t >= HORIZON - RETURN_ALLOWANCE:
                    break
            command, stats = work.result()
            item.update(stats, due=t)
            if t >= HORIZON - RETURN_ALLOWANCE:
                break
            if command is None and not revoked:
                raise Uncertain(stats["refusal"])
            if not revoked:
                actions = list(path(q, command))
                if t + len(actions) + RETURN_ALLOWANCE > HORIZON:
                    break
                for proposed, phase in actions:
                    check = None
                    if item["descent"] is None:
                        check = (
                            item["polls"][-1]
                            if t == item["due"]
                            else ref.compare(visual)
                        )
                        if mode == "watch" and check["changed"]:
                            item.update(
                                revoke=t, conflict=check, revoked_ns=monotonic_ns()
                            )
                            revoked = True
                            break
                        if phase == "lower":
                            item["descent"] = t
                            item["final_view"] = check
                            contacts += 1
                    q = proposed
                    t += 1
                    visual = yield q.copy(), phase, check
            if revoked:
                # The open-loop segment is void. Move above the tabletop before
                # measuring a fresh surface. Never restart the discarded path.
                for q in to_home(q):
                    t += 1
                    visual = yield q.copy(), "retreat", None
                for _ in range(min(4, HORIZON - RETURN_ALLOWANCE - t)):
                    t += 1
                    visual = yield q.copy(), "clear", None
    except Uncertain as exc:
        status, reason = "uncertain", str(exc)
    for q in to_home(q):
        t += 1
        visual = yield q.copy(), "home", None
    for _ in range(6):
        t += 1
        visual = yield q.copy(), "settle", None
    if t > HORIZON:
        raise RuntimeError("Exceeded step limit")
    return dict(status=status, reason=reason, contacts=contacts, steps=t)
