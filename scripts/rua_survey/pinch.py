"""Pick a reachable opposed pair of contacts on an observed, irregular surface."""

from dataclasses import dataclass
from math import atan2, cos, sin, pi

import cv2
import numpy as np

from rua_dojo.arm import Blocked, TABLE, wrap
from rua_dojo.trajectory import Goal


RESOLUTION = 0.00175
HALF = 98


@dataclass(frozen=True)
class Proposal:
    xy: tuple
    width: float
    height: float
    normal: float
    score: float
    variation: float
    samples: int


@dataclass(frozen=True)
class Action:
    pose: Proposal
    approach: Goal
    high: float
    opened: float
    closed: float


def isolate(cloud, selection):
    mask = cloud.within(selection.mask, margin=2)
    points = cloud.xyz - [*selection.target, TABLE]
    high = (points[:, 2] > 0.005) & (
        np.abs(points[:, :2]).max(1) < (HALF - 1) * RESOLUTION
    )
    candidates = points[mask & high]
    if len(candidates) < 125:
        raise Blocked("Insufficient elevated stereo returns")
    grid = np.zeros((2 * HALF + 1,) * 2, np.uint8)
    u, v = (np.rint(candidates[:, :2] / RESOLUTION) + HALF).astype(int).T
    grid[v, u] = 1
    structure = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
    merged = cv2.morphologyEx(grid, cv2.MORPH_CLOSE, structure)
    merged = cv2.morphologyEx(merged, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    n, labels, stats, centers = cv2.connectedComponentsWithStats(merged, 8)
    choices = []
    for j in range(1, n):
        area = stats[j, cv2.CC_STAT_AREA]
        r = float(np.linalg.norm(centers[j] - HALF)) * RESOLUTION
        if area < 72 or r > 0.102:
            continue
        choices.append((area / (1.0 + (r / 0.059) ** 2), j))
    if not choices:
        raise Blocked("No isolated elevated part near the selection")
    choices.sort(reverse=True)
    if len(choices) > 1 and choices[1][0] > 0.79 * choices[0][0]:
        raise Blocked("Multiple incompatible depth components")
    winner = choices[0][1]
    samples = candidates[labels[v, u] == winner]
    footprint = np.column_stack(np.nonzero(labels == winner))[:, ::-1]
    xy = (footprint - HALF) * RESOLUTION
    if len(samples) < 125 or len(samples) < 0.26 * len(xy):
        raise Blocked("Insufficient coverage of the proposed part")
    if np.linalg.norm(np.ptp(xy, axis=0)) > 0.33:
        raise Blocked("Selected object exceeds the measured reach window")
    return xy, samples, points[high]


def directions(points):
    # Include the principal axis and oblique contact candidates.
    _, vec = np.linalg.eigh(np.cov(points.T))
    angle = atan2(vec[1, 0], vec[0, 0])
    for i in range(16):
        yaw = wrap(angle + i * pi / 16, pi)
        yield yaw, np.array([[cos(yaw), -sin(yaw)], [sin(yaw), cos(yaw)]])


def strips(xy):
    # A pad spans several adjacent slices. Require continuous support on
    # both sides, with close to parallel faces under a 16 mm contact strip.
    along = xy[:, 1]
    values = np.rint(along / 0.004).astype(int)
    lo = values.min()
    index = values - lo
    left = np.full(index.max() + 1, np.inf)
    right = -left
    np.minimum.at(left, index, xy[:, 0])
    np.maximum.at(right, index, xy[:, 0])
    for j in range(2, len(left) - 2):
        low, high = left[j - 2 : j + 3], right[j - 2 : j + 3]
        if not np.isfinite(low).all():
            continue
        a, b = np.median(low), np.median(high)
        width = b - a + RESOLUTION
        flex = (np.ptp(low) + np.ptp(high)) * 0.5
        if not 0.007 <= width <= 0.075 or flex > 0.012:
            continue
        if min(high - low) + RESOLUTION < 0.46 * width:
            continue
        yield np.array([0.5 * (a + b), 0.004 * (j + lo)]), width, flex


def proposals(cloud, selection):
    xy, samples, high = isolate(cloud, selection)
    centre = xy.mean(0)
    choices = []
    for yaw, basis in directions(xy):
        plane = xy @ basis
        # Check only contacts with a reasonable balance point. Do not
        # substitute another part if an adjacent object blocks a pad.
        for candidate, width, flex in strips(plane):
            mid = basis @ candidate
            drift = float(np.linalg.norm(mid - centre))
            if drift > 0.066:
                continue
            rough = 150 * flex + 24 * drift + 4 * width
            choices.append((rough, mid, width, flex, yaw, basis))
    scored = []
    for rough, mid, width, flex, yaw, basis in sorted(choices, key=lambda v: v[0]):
        if scored and rough > min(p.score for p in scored) + 0.5:
            break
        centre = basis.T @ mid
        local = np.abs(samples[:, :2] @ basis - centre)
        crop = (local[:, 1] < 0.011) & (local[:, 0] < 0.5 * width + 0.004)
        n = int(crop.sum())
        if n < 40:
            continue
        profile = samples[crop, 2]
        height = float(np.percentile(profile, 75))
        if not 0.008 <= height <= 0.128:
            continue
        delta = np.abs(high[:, :2] @ basis - centre)
        reach = min(0.044, width / 2 + 0.011)
        collision = (
            (delta[:, 1] < 0.014)
            & (delta[:, 0] > reach - 0.003)
            & (delta[:, 0] < reach + 0.008)
            & (high[:, 2] > 0.008)
        )
        if np.count_nonzero(collision) > 8:
            continue
        scatter = float(np.percentile(profile, 80) - np.percentile(profile, 20))
        score = rough + 11 * scatter + max(0.0, 0.014 - height) * 45
        if any(
            np.linalg.norm(mid + selection.target - p.xy) < 0.007
            and abs(wrap(p.normal - yaw, pi)) < 0.24
            for p in scored
        ):
            continue
        scored.append(
            Proposal(
                tuple(mid + selection.target),
                float(width),
                height,
                float(yaw),
                float(score),
                float(flex),
                n,
            )
        )
        if len(scored) >= 28:
            break
    if not scored:
        raise Blocked("No supported opposing surfaces with finger clearance")
    return sorted(scored, key=lambda p: p.score), dict(
        area_mm2=1e6 * RESOLUTION**2 * len(xy),
        points=len(samples),
        span=np.ptp(xy, axis=0),
        height_mm=np.percentile(samples[:, 2], [10, 50, 90]) * 1000,
    )


def route(arm, q, pose):
    # Adjacent fingers should clear the measured width. Align the actual
    # closing axis, without the fourfold symmetry of the square-block tool.
    opened = float(np.clip((pose.width * 0.5 + 0.011 + 0.010) / 0.054, 0.37, 1.0))
    closed = float(np.clip((pose.width * 0.5 - 0.010 + 0.010) / 0.054, 0.07, 0.72))
    gap = 0.044  # Match the conservative full-jaw bounds in the inherited servo.
    offset = max(0.0155, min(0.046, 0.45 * pose.height))
    for tilt in np.arange(0.0, 0.601, 0.05):
        try:
            low = TABLE + offset
            high = low + 0.131
            top = arm.ik([*pose.xy, high], pose.normal, tilt=tilt)
            g = Goal(pose.xy, TABLE, pose.normal, float(tilt), offset, float(top[-1]))
            margin = arm.clearance(g.at(arm, low), gap)
            shift = max(0.0, 0.0011 - margin)
            if shift > 0.014:
                continue
            actual = offset + shift
            if actual > pose.height + 0.007:
                continue
            g = Goal(pose.xy, TABLE, pose.normal, float(tilt), actual, float(top[-1]))
            if arm.clearance(g.at(arm, g.low), gap) < 0.001:
                continue
            if high - g.low < 0.115:
                continue
            if min(arm.clearance(k, 0.044) for k in np.linspace(q, top, 12)) < 0.071:
                continue
            for z in np.linspace(g.low, high, 9):
                g.at(arm, z)
            return Action(pose, g, high, opened, closed)
        except Blocked:
            continue
    raise Blocked("No supported downward approach")


def plan(arm, q, options):
    candidates = []
    for p in options:
        if candidates and p.score > min(v[0] for v in candidates):
            break
        try:
            move = route(arm, q, p)
        except Blocked:
            continue
        candidates.append(
            (p.score + move.approach.tilt * 1.3 + 0.04 * abs(move.approach.roll), move)
        )
    if not candidates:
        raise Blocked("No reachable grasp in the measured region")
    return min(candidates, key=lambda v: v[0])[1]
