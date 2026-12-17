"""Observe finger and palm clearance at both ends of a vessel transfer."""

from dataclasses import replace
from math import atan2, cos, sin, radians, degrees, pi
from unittest.mock import patch

import numpy as np
import perform
from catalog import clear_arm
from contact import EdgeTransfer, Pinch
from gpt_g1.agent_contracts import AxisAlignment
from placement import Uncover, landing, carry_rim
from servo import Refusal


def exit_distance(source, handle):
    """How much of the bowl is underneath the now projecting box?"""
    delta = np.subtract(source.xy, handle.xy)
    n = np.asarray(handle.normal)
    along = float(delta @ n)
    lateral = np.linalg.norm(delta - along * n)
    r = source.width / 2
    if (
        handle.top < source.top + 0.060
        or along >= r + 0.025
        or lateral > handle.length * 0.5 + r + 0.065
    ):
        return 0.0
    needed = r + 2 * handle.width - along
    if needed > 0.115:
        raise Refusal("Insufficient approach to escape from below the box")
    return needed


def receive(scene, op, source, target):
    d = landing(scene, op, source, target)
    if (
        op == "I"
        and target.form == "pull"
        and source.ring
        and exit_distance(source, target)
    ):
        depth = min(0.010, target.width * 0.6)
        return replace(
            d,
            xy=tuple(map(float, np.asarray(d.xy) - np.asarray(target.normal) * depth)),
        )
    return d


def volume(cloud, xy, z, axis):
    delta = cloud[:, :2] - xy
    a = abs(delta @ axis)
    b = abs(delta @ np.array([-axis[1], axis[0]]))
    fingertips = (abs(a - 0.044) < 0.010) & (b < 0.012) & (cloud[:, 2] > z - 0.010)
    palm = (a < 0.085) & (b < 0.023) & (cloud[:, 2] > z + 0.052)
    return int(fingertips.sum()), int(palm.sum())


def plan(scene, frame, hand, source, dest, handle):
    if not source.ring or handle.form != "pull" or source.ring.coverage < 18:
        raise Refusal("Require an exposed rim and projecting drawer pull")
    r = source.ring.radius
    if (
        not 0.034 <= r
        or 2 * r + 0.012 > min(dest.width, dest.length)
        or source.top - source.level < 0.025
    ):
        raise Refusal("Insufficient measured drawer access")
    if source.top - scene.table > 0.095 or dest.level > scene.table + 0.23:
        raise Refusal("Not a low vessel or an accessible floor")
    high = max(scene.table + 0.29, dest.top + 0.108)
    if high > scene.table + 0.40:
        raise Refusal("Insufficient overhead route")
    n = np.asarray(handle.normal)
    origin = atan2(n[1], n[0])
    distance = exit_distance(source, handle)
    depth = min(0.015, (source.top - source.level) * 0.36)
    probe = frame.points()[::3, ::3].reshape(-1, 3)
    points = probe[
        (np.abs(probe[:, :2]).max(axis=1) < 0.48)
        & (probe[:, 2] > scene.table + 0.015)
        & (probe[:, 2] < scene.table + 0.36)
    ]
    points = points[clear_arm(points, hand)]
    via = np.asarray(source.xy) + distance * n
    if distance:
        if np.max(np.abs(via)) + r > 0.419:
            raise Refusal("No lateral escape route")
        # Check for exposed obstructions in the lower portion of the withdrawal.
        rel = points[:, :2] - source.xy
        path = rel - n[None, :] * np.clip(rel @ n, 0, distance)[:, None]
        block = (np.linalg.norm(path, axis=1) < r + 0.002) & (
            np.linalg.norm(rel, axis=1) > r + 0.004
        )
        block &= (points[:, 2] > scene.table + 0.021) & (
            points[:, 2] < source.top + 0.034
        )
        if block.sum() > 6:
            raise Refusal("Obstructed withdrawal")
    candidates = []
    tests = []
    for delta in (0, 30, -30, 45, -45):
        theta = origin + radians(delta)
        axis = np.asarray([cos(theta), sin(theta)])
        offset = (r - 0.006) * axis
        jaw = np.asarray(source.xy) + offset
        end = np.asarray(dest.xy) + offset
        local = source.top + source.ring.slope @ offset
        z = local - depth
        release = dest.top + 0.015 - (0.020 if distance else 0)
        if (
            min(z, release) < scene.table + 0.017
            or max(abs(np.r_[end, jaw, via + offset])) > 0.405
        ):
            continue
        entry = volume(points, jaw, z, axis)
        leave = volume(points, end, release, axis)
        # Raise the release just enough for both fingers to open above a visible lip.
        while leave[0] > 4 and release < dest.top + 0.014:
            release += 0.002
            leave = volume(points, end, release, axis)
        check = dict(delta=delta, entry=entry, leave=leave, height=float(release))
        tests.append(check)
        if max(entry[0], leave[0]) > 4 or entry[1] > 22 or leave[1] > 18:
            continue
        yaw = (theta % pi) - pi / 2
        cost = 2 * entry[1] + 0.25 * leave[1] + abs(delta) / 5
        check["cost"] = cost
        route = EdgeTransfer(
            frame.step,
            "source",
            "receiver",
            yaw,
            tuple(map(float, [*jaw, z])),
            tuple(map(float, [*end, release])),
            float(high),
            (AxisAlignment(1, "x", "receiver"), AxisAlignment(1, "y", "receiver")),
            int(round(degrees(theta))) % 360,
            float(depth),
        )
        candidates.append((cost, route))
    if not candidates:
        raise Refusal("No approach clear at the source and destination")
    return min(candidates, key=lambda item: item[0])[1], n * distance, tests


def transport(scene, f, state, advance, photo, source, dest, info):
    if info["command"][0] != "I" or scene.items[info["refs"][1]].form != "pull":
        return carry_rim(scene, f, state, advance, photo, source, dest, info)
    handle = scene.items[info["refs"][1]]
    info.update(method="clearance", pull=handle.dump())
    route, offset, tests = plan(scene, f, state(), source, dest, handle)
    if np.linalg.norm(offset) > 0:
        jaw = Uncover(
            state,
            advance,
            photo,
            grip=route.grip,
            offset=offset,
            witness=info["feedback"],
        )
    else:
        jaw = Pinch(state, advance, photo, witness=info["feedback"])
    info.update(
        grasp=route.dump(),
        marks=jaw.marks,
        candidates=tests,
        withdrawal=offset.tolist(),
    )
    jaw.run(route)


def execute(*args):
    # Keep the same interpreter, feedback and verification for the whole program.
    with (
        patch.object(perform, "landing", receive),
        patch.object(perform, "carry_rim", transport),
    ):
        return perform.execute(*args)
