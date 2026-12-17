"""Controlled comparison of repeated and additional exposures with measured re-binding."""

from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import replace
from hashlib import sha256
from time import monotonic_ns

from choose import parse
from decide import complete
from execute import (
    WAIT_STEP,
    IDLE,
    PalmServo,
    rebind,
    allocate,
    clearance,
    needs_wrist,
    execute,
)
from products import Paired, payload
from sensing import deposition_evidence, measure
from servo import MotionStop, Refusal, plan
from simulator import BudgetStop
from sweep import approach

MODES = ("single", "twin", "angles", "sweep")


def decide(view, close, language, profile, infer=complete):
    if not view.patches:
        return None, []
    image, params = payload(view, close, language, profile)
    mapping = {i: i for i in view.patches}
    result = infer(params, profile)
    try:
        choice = parse(result["text"], mapping, language)
        valid = True
    except ValueError:
        choice, valid = None, False
    return choice, [
        dict(
            **result,
            variant=0,
            mapping=mapping,
            choice=choice,
            valid=valid,
            image_sha256=sha256(image).hexdigest(),
        )
    ]


def segment(initial, choice, i, evidence, state, photo, advance, use_sweep):
    """Re-measure a single transfer after all previous holds and arm motion."""
    key = choice[i]
    rec = dict(
        source=key,
        receiver=choice[-1],
        camera=monotonic_ns(),
        marks=[],
        dispatched=None,
        after=None,
        evidence=None,
    )
    evidence.append(rec)
    before = measure(photo("recheck"), 2 * i + 2)
    rec.update(before=before.describe(), step=before.frame.step)
    a = rebind(initial.patches[key], before)
    b = rebind(initial.patches[choice[-1]], before, receiving=True)
    rec["refs"] = [a, b]
    route = allocate(
        plan(before, dict(source_ref=a, target_ref=b, relation="inside")),
        i,
        len(choice) - 1,
    )
    if use_sweep:
        route, offset, alternate = approach(before, route)
        rec["alternate"] = alternate
        rec["yaw_rad"] = float(route.source.yaw)
    else:
        offset = clearance(before, route)
    rec["offset_m"] = offset.tolist()
    controller = PalmServo(state, advance, photo, offset)
    rec["marks"] = controller.marks
    rec["dispatched"] = monotonic_ns()
    controller.run(route)
    after = measure(photo("after"), 2 * i + 3)
    rec["after"] = after.describe()

    def inspect(view):
        return deposition_evidence(
            before,
            view,
            before.patches[a],
            before.patches[b],
            controller.empty,
            controller.wrist,
        )

    check = inspect(after)
    if needs_wrist(check):
        rec["overhead"] = check
        wrist = photo("source_wrist")
        if wrist.step != after.frame.step:
            raise ValueError("Wrist and front disagree in time")
        check = inspect(replace(after, frame=wrist))
    rec["evidence"] = check
    return check["supported"]


def play(instruction, profile, mode, state, photo, advance):
    if mode not in MODES:
        raise ValueError(mode)
    if mode == "single":
        return execute(instruction, profile, mode, state, photo, advance)
    begin = monotonic_ns()
    first = measure(photo("look"), 1)
    close = photo("detail")
    side = photo("right") if mode in ("angles", "sweep") else None
    initial = Paired(**vars(first), side=side)
    submitted = monotonic_ns()
    holds = []
    with ThreadPoolExecutor(max_workers=1) as pool:
        job = pool.submit(decide, initial, close, instruction, profile)
        while not job.done():
            remaining = (
                submitted + (len(holds) + 1) * WAIT_STEP - monotonic_ns()
            ) / 1e9
            if remaining > 0 and wait([job], timeout=remaining).done:
                break
            if job.done():
                break
            start = monotonic_ns()
            advance(IDLE, "infer")
            holds.append([start, monotonic_ns()])
        choice, requests = job.result()
    answer = monotonic_ns()
    actions = []
    status, reason = "abstained", None
    if choice:
        try:
            for i in range(len(choice) - 1):
                if not segment(
                    initial, choice, i, actions, state, photo, advance, mode == "sweep"
                ):
                    status = "unconfirmed"
                    break
            else:
                status = "verified"
        except (Refusal, MotionStop, BudgetStop) as exc:
            status, reason = type(exc).__name__, str(exc)
    return dict(
        instruction=instruction,
        begin=begin,
        initial=initial.describe(),
        submitted=submitted,
        holds=holds,
        answer=answer,
        requests=requests,
        choice=choice,
        actions=actions,
        status=status,
        reason=reason,
        end=monotonic_ns(),
    )
