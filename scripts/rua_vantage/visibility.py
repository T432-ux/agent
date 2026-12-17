"""Plan a second camera reveal for a held object in the X5 simulator.

Use the same calibrated camera, link dimensions and capsule radii as the first
reveal. Measure the entire bundle of lines of sight, not just its centre ray.
Estimated clearance is a planning heuristic. Execution still needs a new image.
"""

from dataclasses import dataclass
import math

import numpy as np

from rua_dojo.arm import Blocked, PAD, TABLE, UPPER, WRIST, rz
from rua_dojo.vision import EYE


@dataclass(frozen=True)
class Viewpoint:
    joints: np.ndarray
    gap: float
    cost: float
    travel: float
    height: float


def cone_gap(start, end, origin, centre, radius, thickness, samples=32):
    """Lower bound on visibility for the segment within a link capsule.

    Rays to points within radius of the centre lie in balls of radius u*radius
    along the central ray (u from 0 to 1). Extend u to the real line to obtain
    a conservative bound. The minimum separation from this bundle is 1-Lipschitz
    along each link, so also subtract half the spacing between samples.
    """
    start, end = np.asarray(start, float), np.asarray(end, float)
    ray = np.asarray(centre) - origin
    length2 = ray @ ray
    if not (length2 > radius**2 and radius >= 0 and thickness >= 0 and samples >= 1):
        raise Blocked("Invalid camera or support geometry")
    points = np.linspace(start, end, samples + 1) - origin
    u = (points @ ray) / length2
    d = np.linalg.norm(points - u[:, None] * ray, axis=1)
    # min_s sqrt(d**2 + (s-u)**2 * length2) - s*radius
    gap = d * math.sqrt(1 - radius**2 / length2) - u * radius
    step = np.linalg.norm(end - start) / samples
    return float(min(gap) - thickness - 0.5 * step)


def clearance(arm, q, support, floor):
    """Bound the entire estimated patch, including the occluded bottom edges."""
    if not (
        0.020 <= support.width <= 0.080
        and 0.020 <= support.height <= 0.105
        and TABLE - 0.001 <= floor - support.height <= TABLE + 0.26
        and np.isfinite(support.xy).all()
    ):
        raise Blocked("Invalid measured landing surface")
    centre = np.r_[support.xy, floor - 0.5 * support.height]
    radius = 0.5 * math.sqrt(2 * support.width**2 + support.height**2)
    mount = rz(arm.yaw + q[0])
    shoulder = arm.base + mount @ [0.020, 0.0, 0.1005]
    elbow = shoulder + mount @ [-UPPER * math.cos(q[1]), 0.0, UPPER * math.sin(q[1])]
    palm, rotation = arm.fk(q)
    forearm = palm - WRIST * rotation[:, 0]
    tip = palm + PAD * rotation[:, 0]
    return min(
        cone_gap(a, b, EYE, centre, radius, thickness)
        for a, b, thickness in (
            (shoulder, elbow, 0.047),
            (elbow, forearm, 0.052),
            (forearm, tip, 0.067),
        )
    )


def path_clear(arm, q, other, floor, *, samples=24):
    """Reject an interpolated path if the raised hand would dip near the stack."""
    if samples < 1 or not np.isfinite([*q, *other, floor]).all():
        return False
    for k in np.linspace(q, other, samples + 1):
        if not (
            arm.tcp(k)[2] >= floor + 0.040
            and arm.clearance(k, 0.044) >= floor - TABLE + 0.018
        ):
            return False
    return True


def expose(arm, q, support, floor):
    """One bounded retry, constrained by both motion and line of sight."""
    here = arm.tcp(q)
    baseline = clearance(arm, q, support, floor)
    choices = []
    for distance in (0.047, 0.084, 0.12, 0.16, 0.20):
        for angle in np.arange(24) * math.pi / 12:
            xy = here[:2] + distance * np.array([math.cos(angle), math.sin(angle)])
            if (
                abs(xy[0]) > 0.44
                or abs(xy[1]) > 0.26
                or math.dist(xy, support.xy) < 0.11
            ):
                continue
            for rise in (0.0, 0.036, 0.075):
                point = [*xy, here[2] + rise]
                try:
                    target = arm.ik(point, roll=q[-1])
                except Blocked:
                    continue
                delta = float(np.max(np.abs(target - q)))
                if not 0.06 <= delta <= 0.87:
                    continue
                gap = clearance(arm, target, support, floor)
                if gap < max(0.008, baseline + 0.004):
                    continue
                travel = math.hypot(distance, rise)
                cost = delta + travel - 4.0 * min(0.038, gap)
                choices.append(Viewpoint(target, gap, cost, travel, point[2]))
    for item in sorted(choices, key=lambda r: r.cost):
        if path_clear(arm, q, item.joints, floor):
            return item
    raise Blocked("No raised view clears the full landing patch")
