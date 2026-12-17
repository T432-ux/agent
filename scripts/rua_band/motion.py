"""Compose the pre-existing swept grasp with a measured landing and feedback."""

from dataclasses import replace
from math import dist
from time import monotonic_ns

import numpy as np

from catalog import bind
from execute import PalmServo
from perform import execute
from placement import landing, landed
from servo import plan, MotionStop, Refusal
from sweep import approach
from .surfaces import rebound
from .census import inputs


def split_plan(program, additions):
    touched = [
        (j, step)
        for j, step in enumerate(program)
        if any(x in additions for x in step[1:])
    ]
    if not touched:
        return None
    if len(touched) > 1:
        raise Refusal("Repeated use of a new surface")
    i, step = touched[0]
    if step[0] not in "GI" or step[1] not in additions or step[2] in additions:
        raise Refusal("The new grasp needs a measured receiving surface")
    if any(c[0] in "GILRP" for c in program[:i]):
        raise Refusal("An earlier transport invalidated the exposure")
    if any(step[1] in c[1:] for c in program[i + 1 :]):
        raise Refusal("Cannot reuse a transferred object")
    return tuple(program[:i]), step, tuple(program[i + 1 :])


def transfer(state, advance, photo, older, original, command, info):
    # A later motion, or a new instruction, may invalidate either binding.
    measurement, parts, _ = inputs(photo, state)
    info["new_exposure"] = measurement
    if parts is None:
        raise Refusal("No consistent new measurement")
    fresh, _, added, view = parts
    if abs(fresh.table - original.table) > 0.003:
        raise Refusal("Changed support")
    current = rebound(older, added)
    src = current.feature
    _, target = bind(fresh, original.items[command[2]])
    receiver = landing(fresh, command[0], src, target)
    if dist(receiver.xy, src.xy) < 0.060 or receiver.width < src.width + 0.015:
        raise Refusal("No distinct receiving area with clearance")
    if receiver.form not in ("rim", "plane"):
        raise Refusal("Unsupported destination")
    proxy = replace(
        current.fine,
        xy=np.array(receiver.xy),
        top=receiver.top,
        width=receiver.width,
        length=receiver.length,
        yaw=receiver.yaw,
    )
    # All previously measured obstacles remain in the view for height and sweep checks.
    chart = replace(view, patches=dict(view.patches, body=current.fine, receiver=proxy))
    route = plan(
        chart, dict(source_ref="body", target_ref="receiver", relation="inside")
    )
    route, offset, alternate = approach(chart, route)
    if (
        route.source.top - route.grasp_z < 0.002
        or route.grasp_z < max(view.table, fresh.table) + 0.0139
    ):
        raise Refusal("Insufficient measured closing band")
    info.update(
        receiver=receiver.dump(),
        offset=offset.tolist(),
        alternate=alternate,
        grip=route.grasp_z,
        yaw=route.source.yaw,
        path=[p.tolist() for p in route.waypoints],
    )
    actor = PalmServo(state, advance, photo, offset)
    info["marks"] = actor.marks
    actor.run(route)
    # Contact, retention and release are checked by the existing servo. Finish
    # only if one view verifies both the old site and new receiving area.
    result = photo("outcome")
    proof = landed(result, fresh, src, receiver)
    info.update(evidence=proof, verified_at=monotonic_ns())
    if not proof["confirmed"]:
        raise MotionStop("No evidence of relocation")


def perform(additions, program, initial, state, photo, advance, rec):
    parts = split_plan(program, additions)
    if parts is None:
        return execute(program, initial, state, photo, advance, rec)
    prefix, cmd, following = parts
    if prefix:
        execute(prefix, initial, state, photo, advance, rec)
    piece = dict(command=cmd, marks=[], method="surface")
    rec["segments"].append(piece)
    transfer(state, advance, photo, additions[cmd[1]], initial, cmd, piece)
    if following:
        execute(following, initial, state, photo, advance, rec)
