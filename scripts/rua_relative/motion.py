"""Bind relative operations to a measured, unobstructed horizontal surface."""

from dataclasses import replace
from math import dist
import numpy as np

from control import Segment, Skill
from world import HI, HOME, LO


class Unclear(ValueError):
    pass


def close_shape(a, b):
    return (
        a.same(b)
        and max(abs(a.width - b.width), abs(a.length - b.length), abs(a.z - b.z))
        <= 0.007
    )


def locate(shot, reference, near=None, max_move=0.085):
    now = shot.match(reference)
    if now is None or not close_shape(reference, now):
        raise Unclear("Cannot identify the current surface")
    if near is not None and dist(near, now.xy) > max_move:
        raise Unclear("Unresolved displacement")
    return now


def landmark(shot, reference, near):
    """A confirmed release may roll onto another face before the next pickup.

    Permit a permuted rigid extent only for measuring a landmark. The top
    slice of a curved side is narrower than its diameter. This can never
    authorize a grasp on that slice.
    """
    now = shot.match(reference)
    if now is None or dist(near, now.xy) > 0.085:
        raise Unclear("Missing or displaced landmark")
    original = sorted((reference.z, reference.length, reference.width))
    current = sorted((now.z, now.length, now.width))
    rectangular = all(abs(a - b) < 0.0065 for a, b in zip(original, current))
    curved = (
        abs(reference.width - reference.length) < 0.0045
        and abs(now.length - reference.z) < 0.005
        and abs(now.z - reference.width) < 0.005
        and 0.29 * now.z < now.width < 0.74 * now.z
    )
    if not (rectangular or curved):
        raise Unclear("Unresolved landmark shape")
    return now


def clear_cell(image, goal, *, radius=0.066):
    # Bound the local footprint using the calibrated overhead depth, including
    # neutral clutter that is not accepted as a manipulable patch.
    _, depth, k, pose = image
    xyz = np.array([*goal, 0.0])
    local = pose[:3, :3].T @ (xyz - pose[:3, 3])
    if local[2] <= 0 or not np.allclose(pose[:3, 2], [0, 0, -1], atol=1e-5):
        raise Unclear("Need a flat overhead view")
    u, v = (k @ local)[:2] / local[2]
    rx = radius * k[0, 0] / local[2]
    ry = radius * k[1, 1] / local[2]
    h, w = depth.shape
    if u - rx < 0 or u + rx >= w or v - ry < 0 or v + ry >= h:
        raise Unclear("Placement outside the camera")
    y0, y1 = int(v - ry), int(v + ry) + 1
    x0, x1 = int(u - rx), int(u + rx) + 1
    grid_y, grid_x = np.ogrid[y0:y1, x0:x1]
    inside = ((grid_x + 0.5 - u) / rx) ** 2 + ((grid_y + 0.5 - v) / ry) ** 2 <= 1
    points = depth[y0:y1, x0:x1][inside]
    if len(points) < 200 or not np.isfinite(points).all():
        raise Unclear("Insufficient surface evidence")
    plain = np.abs(points - local[2]) < 0.002
    if np.mean(plain) < 0.985 or np.sum(points < local[2] - 0.009) > 12:
        raise Unclear("Landing area not verified clear")
    return round(float(np.mean(plain)), 6)


def bounds(goal):
    if len(goal) != 2 or not all(
        lo + 0.012 <= v <= hi - 0.012 for v, lo, hi in zip(goal, LO[:2], HI[:2])
    ):
        raise Unclear("Target outside usable table")


def envelope(shot, source):
    if shot.match(source) is None or source.kind != "piece":
        raise Unclear("Need one identifiable solid")
    if not (
        0.025 < source.width < 0.066
        and 0.032 < source.z < 0.067
        and source.length < 0.078
    ):
        raise Unclear("Unsupported grasp size")
    for other in shot.regions.values():
        if other is not source and dist(source.xy, other.xy) < 0.103:
            raise Unclear("Insufficient space around the grasp")


def segments(source, goal):
    bounds(source.xy)
    bounds(goal)
    if dist(source.xy, goal) < 0.082:
        raise Unclear("Overlapping pick and place")
    z = max(0.022, source.z * 0.51)

    def cmd(where, height, closed):
        return np.array(
            [*where, height, 0.0, 0.0, source.yaw, 0.008 if closed else 0.052]
        )

    return (
        Segment("approach", cmd(source.xy, 0.15, False)),
        Segment("descend", cmd(source.xy, z, False), 1),
        Segment("close", cmd(source.xy, z, True), 4),
        Segment("lift", cmd(source.xy, 0.15, True)),
        Segment("carry", cmd(goal, 0.15, True)),
        Segment("lower", cmd(goal, z + 0.012, True), 1),
        Segment("release", cmd(goal, z + 0.012, False), 3),
        Segment("withdraw", cmd(goal, 0.15, False)),
        Segment("clear", np.array(HOME), 3),
    )


class Placement(Skill):
    """Reuse the existing encoder servo and contact guards for a free table patch."""

    def __init__(self, shot, source, goal, encoder):
        envelope(shot, source)
        self.shot = shot
        self.pick = next(k for k, p in shot.regions.items() if p is source)
        self.segments = segments(source, goal)
        self.cursor = self.steady = self.elapsed = 0
        self.goal = np.clip(encoder, LO, HI)
        self.changes = []
        self.contact = False
        self.target = tuple(goal)

    def redirect(self, goal, actual):
        if (
            not self.contact
            or self.phase not in ("carry", "lower")
            or actual[2] < 0.14
            or actual[6] < 0.014
        ):
            raise Unclear("Redirect requires a confirmed elevated hold")
        bounds(goal)
        if dist(self.shot.regions[self.pick].xy, goal) < 0.082:
            raise Unclear("Overlapping redirect")
        changed = []
        for s in self.segments:
            if s.phase in ("carry", "lower", "release", "withdraw"):
                target = s.target.copy()
                target[:2] = goal
                s = replace(s, target=target)
            changed.append(s)
        self.segments = tuple(changed)
        self.target = tuple(goal)
        self.cursor = next(i for i, s in enumerate(changed) if s.phase == "carry")
        self.steady = self.elapsed = 0
        self.goal = np.clip(actual, LO, HI)
        self.goal[-1] = self.segments[self.cursor].target[-1]
