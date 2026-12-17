"""Rebind measured features after every operation, check evidence, stop on doubt."""

from concurrent.futures import ThreadPoolExecutor, wait
import math
from time import monotonic_ns

import numpy as np

from articulation import Contact, difference, front
from catalog import bind, observe
from commands import infer, parse
from placement import body, carry_rim, landed, landing
from servo import MotionStop, Refusal
from simulator import BudgetStop

HOLD = [0.0] * 6 + [-1.0]


def contact(op, src, target, scene, state, advance, photo, step):
    home = state()
    arm = Contact(state, advance, photo)
    step["marks"] = arm.marks
    if op == "O":
        arm.pull(scene, src)
    elif op == "C":
        arm.push_closed(scene, src)
    elif op in "TF":
        arm.rotate(scene, src, 1 if op == "T" else -1)
    elif op == "P":
        arm.push_front(scene, src, target)
    else:
        raise Refusal("Unknown contact")
    arm.drive(home[:3], 0.0, False, "clear", tolerance=0.010, sustain=10)


def verify_contact(op, scene, old, reference):
    if op in "OC":
        slide = (0.114, 0.204) if op == "O" else (-0.216, -0.070)
        k, new = bind(scene, old, slide=slide)
        distance = float((np.asarray(new.xy) - old.xy) @ old.normal)
        return new, dict(confirmed=True, ref=k, slide=distance)
    if op == "P":
        goal = front(old, reference)
        possible = [
            (k, f)
            for k, f in scene.items.items()
            if f.form == old.form
            and abs(f.width - old.width) < 0.016
            and math.dist(f.xy, goal) < 0.050
        ]
        if len(possible) != 1:
            raise MotionStop("No unique measured edge at the requested offset")
        k, new = possible[0]
        return new, dict(confirmed=True, ref=k, error=math.dist(new.xy, goal))
    k, new = bind(scene, old, radius=0.025)
    turn = difference(new.yaw, old.yaw)
    return new, dict(
        confirmed=turn * (1 if op == "T" else -1) > math.radians(36), ref=k, turn=turn
    )


def execute(program, initial, state, photo, advance, rec, clock=monotonic_ns):
    bound = initial.items.copy()
    active = photo("preflight")
    scene = observe(active, state())
    rec["preflight"] = scene.dump()
    if abs(scene.table - initial.table) > 0.004:
        raise Refusal("Support plane changed")
    for j, cmd in enumerate(program):
        op = cmd[0]
        action = dict(command=cmd, step=scene.step, feedback={}, marks=[])
        rec["segments"].append(action)
        keys = [bind(scene, bound[k]) for k in cmd[1:]]
        if len(set(k for k, _ in keys)) != len(keys):
            raise Refusal("The source and destination coincide")
        action["refs"] = [k for k, _ in keys]
        s = keys[0][1]
        target = keys[1][1] if len(keys) == 2 else None
        if op in "GILR":
            dest = landing(scene, op, s, target)
            action["receiver"] = dest.dump()
            if s.ring:
                carry_rim(scene, active, state, advance, photo, s, dest, action)
            else:
                body(scene, state, advance, photo, s, dest, action)
        else:
            contact(op, s, target, scene, state, advance, photo, action)
        f = photo("outcome")
        action["observation"] = f.step
        after = observe(f, state())
        action["after"] = after.dump()
        if abs(scene.table - after.table) > 0.004:
            raise MotionStop("Inconsistent landing plane")
        if op in "GILR":
            proof = landed(f, scene, s, dest)
            # Reusing a moved source would require an independent identity
            # match, not the previous location or the requested landing point.
            if any(cmd[1] in later[1:] for later in program[j + 1 :]):
                raise MotionStop("Unverified re-use of transported material")
        else:
            now, proof = verify_contact(op, after, s, target)
            bound[cmd[1]] = now
        action["evidence"] = proof
        action["verified_at"] = clock()
        if not proof["confirmed"]:
            raise MotionStop("Missing postcondition")
        active, scene = f, after


def play(
    words, profile, mode, state, photo, advance, *, decide=infer, clock=monotonic_ns
):
    rec = dict(
        instruction=words,
        begin=clock(),
        requests=[],
        holds=[],
        segments=[],
        status="abstained",
        reason=None,
        dispatched=None,
    )

    def command(u, phase):
        if rec["dispatched"] is None:
            rec["dispatched"] = clock()
        return advance(u, phase)

    try:
        first = photo("initial")
        scene = observe(first, state())
        rec["initial"] = scene.dump()
        t = rec["submitted"] = clock()
        with ThreadPoolExecutor(max_workers=1) as pool:
            job = pool.submit(decide, first, scene, words, profile, mode)
            while not job.done():
                due = t + 50_000_000 * (len(rec["holds"]) + 1)
                delta = (due - clock()) * 1e-9
                if delta > 0 and wait([job], timeout=delta).done:
                    break
                if job.done():
                    break
                start = clock()
                advance(HOLD, "infer")
                rec["holds"].append([start, clock()])
            q = job.result()
        rec["answer"] = clock()
        rec["requests"].append(q)
        rec["program"] = list(parse(q["text"], scene.items))
        if rec["program"]:
            execute(rec["program"], scene, state, photo, command, rec, clock)
            rec["status"] = "verified"
    except (Refusal, MotionStop, BudgetStop) as error:
        rec.update(status=type(error).__name__, reason=str(error))
    rec["end"] = clock()
    return rec
