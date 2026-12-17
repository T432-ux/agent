"""Physical execution for a newly measured clear disk or sloped support."""

from dataclasses import asdict
from time import monotonic_ns

import numpy as np
from catalog import bind
from controller import HOLD
from perform import execute as ordinary
from placement import body, landed
from servo import Refusal, MotionStop

from .scan import inputs, same
from .tilt import Orient, deliver


def surface(cloud, plane, shaft):
    rel = cloud.reshape(-1, 3) - plane.foot
    along = rel @ plane.uphill
    across = rel @ plane.parallel
    height = rel @ plane.normal
    mask = (
        (along > -0.02)
        & (along < shaft.height + 0.018)
        & (abs(across) < shaft.radius + 0.02)
        & (height > 0.010)
        & (height < shaft.radius * 3 + 0.043)
    )
    return np.c_[along[mask], across[mask], height[mask]]


def evidence(before, after, plane, shaft, top):
    baseline = surface(before, plane, shaft)
    points = surface(after, plane, shaft)
    old = np.linalg.norm(after[:, :, :2] - shaft.origin, axis=-1)
    end = np.count_nonzero(
        (old < shaft.radius + 0.004) & (np.abs(after[:, :, 2] - top) < 0.011)
    )
    count = len(points)
    middle = span = None
    if count:
        middle = np.median(points, axis=0)
        span = np.ptp(np.percentile(points[:, 0], [3, 97]))
    passed = (
        end < 28
        and count >= 125
        and count >= 4 * len(baseline) + 75
        and span >= shaft.height * 0.56
        and abs(middle[1]) < 0.035
    )
    return dict(
        source_count=int(end),
        before=len(baseline),
        after=count,
        span=float(span) if count else None,
        center=middle.tolist() if count else None,
        confirmed=bool(passed),
    )


def dispatch(mode, choices, program, original, state, photo, advance, record):
    custom = set(k for k, v in original.items.items() if v.form == "incline")
    touched = any(k in custom for step in program for k in step[1:])
    if touched and not (
        len(program) == 1 and program[0][0] == "G" and program[0][2] in custom
    ):
        raise Refusal("Sloped placement requires a single measured transfer")
    if mode == "desk" or choices is None or len(program) != 1 or program[0][0] != "G":
        return ordinary(program, original, state, photo, advance, record)
    cmd = program[0]
    first = (cmd[1], cmd[2])
    if touched and first not in choices.tilted:
        raise Refusal("No matching grip and inclined support")
    if not touched and first not in choices.flat:
        return ordinary(program, original, state, photo, advance, record)
    view, fresh, frame = inputs(photo, state)
    record["survey"] = view
    if not fresh or abs(original.table - fresh.regular.table) > 0.003:
        raise Refusal("Could not confirm support")
    fk, src = bind(fresh.expanded, original.items[cmd[1]], radius=0.010)
    sk, dest = bind(fresh.expanded, original.items[cmd[2]], radius=0.010)
    pair = (fk, sk)
    if fk == sk or fk not in fresh.objects:
        raise Refusal("Lost the grasp profile")
    shape = fresh.objects[fk]
    if abs(choices.objects[cmd[1]].radius - shape.radius) > 0.003:
        raise Refusal("Measured radius changed")
    stage = dict(
        command=cmd,
        feedback={},
        marks=[],
        refs=list(pair),
        shape=asdict(shape),
        step=frame.step,
    )
    record["segments"].append(stage)
    if touched:
        if pair not in fresh.tilted or not same(
            fresh.tilted[pair], choices.tilted[first]
        ):
            raise Refusal("Lost the tilted surface")
        slope = fresh.tilted[pair]
        hand = Orient(state, advance, photo)
        stage.update(method="inclined", receiver=asdict(slope), marks=hand.marks)
        deliver(hand, shape, slope, fresh.regular.table, ratio=0.85)
        cloud = frame.points()

        def assess(f):
            return evidence(cloud, f.points(), slope, shape, src.top)
    else:
        if pair not in fresh.flat:
            raise Refusal("No room for a shifted release")
        disk = fresh.flat[pair]
        stage.update(method="near", receiver=disk.dump(), support=dest.dump())
        body(fresh.regular, state, advance, photo, src, disk, stage)

        def assess(f):
            proof = landed(f, fresh.regular, src, disk)
            xyz = f.points().reshape(-1, 3)
            tops = xyz[
                (np.linalg.norm(xyz[:, :2] - disk.xy, axis=1) < 0.039)
                & (np.abs(xyz[:, 2] - disk.level - shape.height) < 0.014)
            ]
            return dict(
                proof,
                high=len(tops),
                confirmed=bool(proof["confirmed"] and len(tops) >= 20),
            )

    end = photo("outcome")
    proof = assess(end)
    for _ in range(6):
        advance(HOLD, "check")
    again = photo("outcome")
    last = assess(again)
    stable = True
    if touched and proof["center"] and last["center"]:
        stable = bool(
            np.linalg.norm(np.subtract(proof["center"], last["center"])) < 0.004
        )
    stage.update(
        observation=again.step,
        evidence=dict(
            first=proof,
            last=last,
            stable=stable,
            confirmed=proof["confirmed"] and last["confirmed"] and stable,
        ),
        verified_at=monotonic_ns(),
    )
    if not stage["evidence"]["confirmed"]:
        raise MotionStop("No persistent transfer evidence")
