"""Test a standing round profile against a second RGB view and measured reach.

The same fitting procedure applies to any sufficiently uniform tall body. No
mesh, object name, true pose, layout identifier or task reward is available.
"""

from dataclasses import dataclass
from math import atan2, pi
import cv2
import numpy as np
from scipy.optimize import least_squares

from rua_dojo.arm import Blocked, TABLE
from rua_dojo.trajectory import Goal
from rua_dojo.vision import project, surface
from rua_survey.pinch import Action, Proposal
from rua_survey.selection import Region


@dataclass(frozen=True)
class Body:
    xy: tuple
    radius: float
    shoulder: float
    residual: float


def largest(mask):
    n, labels, sizes, _ = cv2.connectedComponentsWithStats(
        np.asarray(mask, np.uint8), 8
    )
    if n < 2:
        return None
    i = 1 + int(np.argmax(sizes[1:, 4]))
    return labels == i


def region(mask, hue):
    box = cv2.boundingRect(np.uint8(mask))
    v, u = np.nonzero(mask)
    target = tuple(surface([np.mean(u), np.mean(v)], TABLE + 0.036))
    return Region(box, mask.astype(np.uint8), target, float(np.median(hue[mask])))


def split(rgb, item):
    """Offer separate candidates only for large, spatially distinct lobes."""
    hue, sat, val = cv2.split(cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV))
    valid = item.mask > 0
    vivid = largest(valid & (sat >= 60) & (val > 60) & (np.ptp(rgb, axis=2) > 37))
    pale = largest(valid & (sat < 42) & (val > 108))
    if vivid is None or pale is None:
        return {}
    if min(vivid.sum(), pale.sum()) < max(180, 0.19 * valid.sum()):
        return {}
    if (vivid.sum() + pale.sum()) / valid.sum() < 0.64:
        return {}
    a, b = (region(m, hue) for m in (vivid, pale))
    if min(*a.box[2:], *b.box[2:]) < 14:
        return {}
    if np.linalg.norm(np.subtract(a.target, b.target)) < 0.065:
        return {}
    if max(a.box[3] / a.box[2], b.box[3] / b.box[2]) < 1.35:
        return {}
    return {
        chr(65 + i): v for i, v in enumerate(sorted((a, b), key=lambda v: v.target))
    }


def silhouette(candidate):
    """Fit the convex supports of two horizontal circles to the complete mask."""
    x, y, w, h = candidate.box
    if not (
        14 <= w <= 55 and 1.35 <= h / w <= 4.8 and candidate.mask.sum() >= 0.54 * w * h
    ):
        return None
    theta = np.arange(72) * pi / 36
    ring = np.column_stack([np.cos(theta), np.sin(theta)])
    pixels = np.column_stack(np.nonzero(candidate.mask)[::-1])
    outer = (pixels @ ring.T).max(0) + 0.5
    start = surface([x + w / 2, y + h - 0.42 * w], TABLE)

    def errors(p):
        a, b, r, z = p
        disc = ring * r + [a, b]
        cloud = np.vstack(
            [
                np.column_stack([disc, np.full(len(ring), level)])
                for level in (TABLE, TABLE + z)
            ]
        )
        return (project(cloud) @ ring.T).max(0) - outer

    fit = least_squares(
        errors,
        [*start, 0.025, 0.115],
        bounds=([*(start - 0.060), 0.010, 0.065], [*(start + 0.060), 0.043, 0.195]),
        loss="soft_l1",
        f_scale=1,
        max_nfev=30,
    )
    a, b, r, z = fit.x
    err = float(np.percentile(abs(errors(fit.x)), 90))
    if (
        not fit.success
        or err > 1.75
        or not 0.014 <= r <= 0.034
        or not 0.095 <= z <= 0.150
        or z < 3.2 * r
    ):
        return None
    return Body((float(a), float(b)), float(r), float(z), err)


def corroborate(cloud, candidate, body):
    """Require elevated, matching material within the inferred round footprint."""
    delta = cloud.xyz[:, :2] - body.xy
    radius = np.linalg.norm(delta, axis=1)
    z = cloud.xyz[:, 2] - TABLE
    hue, sat, val = cv2.split(
        cv2.cvtColor(cloud.rgb.reshape(-1, 1, 3), cv2.COLOR_RGB2HSV)
    )
    good = (
        (np.abs((hue.astype(float) - candidate.hue + 90) % 180 - 90) < 11)
        & (sat > 50)
        & (val >= 45)
    )
    sampled = (
        (radius <= body.radius + 0.004)
        & (z > 0.040)
        & cloud.within(candidate.mask, margin=3)
    )
    matching = sampled & good.ravel()
    n = int(matching.sum())
    if n < 125 or n < 0.74 * sampled.sum():
        raise Blocked("No consistent stereo surface at the selected profile")
    mid = float(np.median(z[matching]))
    extent = float(np.linalg.norm(np.ptp(delta[matching], axis=0)))
    if abs(mid - body.shoulder) > 0.022 or extent < 1.1 * body.radius:
        raise Blocked("Estimated shoulder and wrist surface disagree")
    return dict(support=n, nearby=int(sampled.sum()), median=mid, extent=extent)


def reach(cloud, body, proof, arm, q):
    """Close across the measured body, keeping the plane of lean radial."""
    x, y = body.xy
    az = atan2(y - arm.base[1], x - arm.base[0])
    lateral = np.array([-np.sin(az), np.cos(az)])
    radial = np.array([np.cos(az), np.sin(az)])
    delta = cloud.xyz[:, :2] - body.xy
    sideways = abs(delta @ lateral)
    fore = abs(delta @ radial)
    z = cloud.xyz[:, 2] - TABLE
    offset = min(body.shoulder, proof["median"]) - 0.007
    if not 0.082 <= offset <= 0.135:
        raise Blocked("No observed upper contact band")
    corridor = (
        (sideways > 0.040) & (sideways < 0.054) & (fore < 0.034) & (z > offset - 0.022)
    )
    if int(corridor.sum()) > 8:
        raise Blocked("Finger clearance obstructed")
    low = TABLE + offset
    top = low + 0.126
    for tilt in np.arange(0, 0.481, 0.025):
        try:
            high = arm.ik([x, y, top], roll=0.0, tilt=tilt)
            approach = Goal(body.xy, TABLE, az + pi / 2, float(tilt), offset, 0.0)
            if (
                min(arm.clearance(test, 0.044) for test in np.linspace(q, high, 23))
                < 0.16
            ):
                continue
            if (
                min(
                    arm.clearance(approach.at(arm, t), 0.044)
                    for t in np.linspace(low, top, 15)
                )
                < 0.048
            ):
                continue
            pose = Proposal(
                body.xy,
                2 * body.radius,
                body.shoulder,
                az + pi / 2,
                0.0,
                body.residual,
                proof["support"],
            )
            return Action(pose, approach, top, 1.0, round(body.radius / 0.054, 6))
        except Blocked:
            continue
    raise Blocked("No reachable elevated grasp")
