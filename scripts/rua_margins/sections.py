"""Measure continuous opposing material or a narrow raised section from RGB stereo."""

from math import atan2, pi

import numpy as np
from rua_dojo.arm import Blocked, TABLE
from rua_dojo.trajectory import Goal
from rua_dojo.vision import project, surface
from rua_survey.pinch import Action, Proposal, plan, proposals


def continuous(xyz, origin, axis, obstacles):
    """A pad needs supported neighbours, not just two peaks from wires or a rim."""
    normal = np.array((-axis[1], axis[0]))
    u = xyz[:, :2] @ axis
    w = xyz[:, :2] @ normal
    slices = {}
    step = 0.006
    for i in range(round(u.min() / step), round(u.max() / step) + 1):
        take = np.abs(u - i * step) < step / 2
        if take.sum() < 70:
            continue
        values = w[take]
        left, right = np.percentile(values, [3, 97])
        width = right - left
        if not 0.014 < width < 0.057:
            continue
        density = np.histogram(values, bins=10, range=(left, right))[0]
        if np.count_nonzero(density >= max(3, len(values) * 0.014)) < 9:
            continue
        height = np.percentile(xyz[take, 2], 80)
        if 0.014 < height < 0.074:
            slices[i] = ((left + right) / 2, width, height)
    options = []
    centre = xyz[:, :2].mean(axis=0)
    for i in sorted(slices):
        indices = np.arange(i - 2, i + 3)
        if not all(j in slices for j in indices):
            continue
        widths = np.array([slices[j] for j in indices])
        c, b, h = widths.T
        slope, intercept = np.polyfit((indices - i) * step, c, 1)
        variation = np.ptp(b)
        if abs(slope) > 0.30 or variation > 0.007 or np.ptp(h) > 0.010:
            continue
        xy = axis * i * step + normal * intercept
        drift = np.linalg.norm(xy - centre)
        if drift > 0.068:
            continue
        facing = (normal - slope * axis) / np.hypot(1, slope)
        outward = np.array((-facing[1], facing[0]))
        width = float(np.median(b) + 0.00175)
        height = float(np.median(h))
        world = xy + origin
        delta = obstacles[:, :2] - world
        dist = np.abs(delta @ facing)
        lane = width / 2 + 0.011
        blocked = (
            (np.abs(delta @ outward) < 0.014)
            & (dist > lane - 0.003)
            & (dist < lane + 0.008)
            & (obstacles[:, 2] > TABLE + 0.008)
        )
        if int(blocked.sum()) > 8:
            continue
        local = xyz[np.abs(u - i * step) < 0.011]
        flatness = float(
            np.percentile(local[:, 2], 80) - np.percentile(local[:, 2], 20)
        )
        cost = 25 * drift + 100 * variation + 11 * flatness + abs(slope) * 0.25
        options.append(
            Proposal(
                tuple(world),
                width,
                height,
                atan2(*facing[::-1]),
                float(cost),
                float(variation),
                len(local),
            )
        )
    if not options:
        raise Blocked("No continuous pad-width section with open approach lanes")
    return sorted(options, key=lambda p: p.score)


def upright(xyz, target, cloud, arm, q):
    """Require agreement of the upper contour, stereo centre and wide footprint."""
    footprint = xyz[xyz[:, 2] < 0.025, :2]
    shaft = xyz[xyz[:, 2] > 0.085]
    if len(footprint) < 300 or len(shaft) < 200:
        raise Blocked("No corroborated high section")
    bounds = np.percentile(shaft[:, :2], [3, 97], axis=0)
    diameter = np.linalg.norm(bounds[1] - bounds[0])
    foot = np.percentile(footprint, [3, 97], axis=0)
    if not 0.010 < diameter < 0.045 or min(foot[1] - foot[0]) < 1.5 * diameter:
        raise Blocked("Upper profile not distinct from footprint")
    xy = np.median(shaft[:, :2], axis=0) + target.target
    if np.linalg.norm(foot.mean(0) + target.target - xy) > 0.015:
        raise Blocked("Upper profile not over the supporting footprint")
    x, y, w, h = target.box
    levels = np.arange(0.085, 0.222, 0.001)
    pixels = project(np.column_stack([np.tile(xy, (len(levels), 1)), TABLE + levels]))
    top = float(levels[np.argmin(abs(pixels[:, 1] - y))])
    peak = float(np.percentile(shaft[:, 2], 95))
    if not 0.125 < top < 0.209 or not 0.098 < peak or top - peak > 0.070:
        raise Blocked("Unresolved vertical extent")
    thickness = []
    for j in range(y + 2, y + round(h * 0.38), 2):
        row = np.flatnonzero(target.mask[j])
        if len(row) < 2:
            continue
        index = np.argmin(abs(pixels[:, 1] - j))
        if abs(row.mean() - pixels[index, 0]) > 3.5:
            raise Blocked("Upper section off axis")
        sides = [
            surface([v, j], TABLE + levels[index])
            for v in (row[0] - 0.5, row[-1] + 0.5)
        ]
        thickness.append(np.linalg.norm(np.subtract(*sides)))
    if len(thickness) < 8 or np.ptp(thickness) > 0.017:
        raise Blocked("Inconsistent upper section")
    width = float(np.median(thickness))
    if not 0.009 < width < 0.031 or diameter > 2.6 * width:
        raise Blocked("Insufficient opposing material on upper profile")
    # Close transversely with respect to the arm. The slant of the wrist must
    # not turn into a difference in finger heights.
    az = atan2(*(xy - arm.base[:2])[::-1])
    sideways = np.array([-np.sin(az), np.cos(az)])
    radial = np.array([np.cos(az), np.sin(az)])
    delta = cloud.xyz[:, :2] - xy
    across = abs(delta @ sideways)
    offset = min(top - 0.023, peak + 0.021)
    if top - offset > 0.049 or offset < 0.091:
        raise Blocked("Palm clearance not established")
    opened = float(np.clip((0.5 * width + 0.025) / 0.054, 0.60, 1.0))
    gap = opened * 0.054 - 0.010
    lane = (
        (across > gap - 0.003)
        & (across < gap + 0.012)
        & (abs(delta @ radial) < 0.038)
        & (cloud.xyz[:, 2] > TABLE + offset - 0.022)
    )
    if int(lane.sum()) > 8:
        raise Blocked("Obstructed upper contact band")
    low = TABLE + offset
    high = low + 0.116
    for tilt in np.arange(0, 0.721, 0.01):
        approach = Goal(tuple(xy), TABLE, az + pi / 2, float(tilt), offset, 0.0)
        try:
            high_q = approach.at(arm, high)
            if (
                min(arm.clearance(test, 0.044) for test in np.linspace(q, high_q, 22))
                < 0.095
            ):
                continue
            if (
                min(
                    arm.clearance(approach.at(arm, t), 0.044)
                    for t in np.linspace(low, high, 15)
                )
                < 0.06
            ):
                continue
        except Blocked:
            continue
        pose = Proposal(
            tuple(xy),
            width,
            top,
            az + pi / 2,
            0.0,
            float(np.ptp(thickness)),
            len(shaft),
        )
        return (
            Action(pose, approach, high, opened, max(0.07, width / 0.108)),
            dict(method="upper", peak=peak, top=top, width=width, diameter=diameter),
            1,
        )
    raise Blocked("No vertical stroke with upper-section clearance")


def choose(cloud, target, arm, q):
    match = cloud.within(target.mask, margin=2) & (cloud.xyz[:, 2] > TABLE + 0.005)
    xyz = cloud.xyz[match] - [*target.target, TABLE]
    if len(xyz) < 125 or not np.isfinite(xyz).all():
        raise Blocked("No reliable stereo section")
    eigen, axes = np.linalg.eigh(np.cov(xyz[:, :2].T))
    axis = axes[:, 1]
    span = float(np.ptp(np.percentile(xyz[:, :2] @ axis, [2, 98])))
    if span > 0.169 and eigen[1] > 7 * eigen[0]:
        options = continuous(xyz, np.asarray(target.target), axis, cloud.xyz)
        info = dict(
            method="continuous",
            span=span,
            points=len(xyz),
            elongation=float(eigen[1] / max(1e-9, eigen[0])),
        )
    elif np.percentile(xyz[:, 2], 97) > 0.104 and target.box[3] > 1.45 * target.box[2]:
        return upright(xyz, target, cloud, arm, q)
    else:
        options, info = proposals(cloud, target)
    return plan(arm, q, options), info, len(options)
