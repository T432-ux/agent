"""Move a held object above the work plane to expose an occluded landing area."""

import math
import numpy as np
from .arm import Blocked, rz, UPPER, WRIST, PAD
from .vision import EYE


def optical_margin(arm, q, aim):
    """Approximate clearance between the camera ray and arm link capsules."""
    rot = rz(arm.yaw + q[0])
    shoulder = arm.base + rot @ [0.02, 0, 0.1005]
    elbow = shoulder + rot @ [-UPPER * math.cos(q[1]), 0, UPPER * math.sin(q[1])]
    palm, hand = arm.fk(q)
    tip = palm + PAD * hand[:, 0]
    forearm = palm - WRIST * hand[:, 0]
    ray = EYE - aim
    score = []
    for start, end, radius in (
        (shoulder, elbow, 0.047),
        (elbow, forearm, 0.052),
        (forearm, tip, 0.067),
    ):
        rel = np.linspace(start, end, 13) - aim
        t = np.clip(rel @ ray / np.dot(ray, ray), 0.0, 1.0)
        gap = np.linalg.norm(rel - t[:, None] * ray, axis=1)
        score.append(float(np.min(gap)) - radius)
    return min(score)


def reveal(arm, current, support, floor):
    """Select a reachable raised pose without crossing the landing surface low."""
    point = arm.tcp(current)
    aim = np.r_[support.xy, floor - 0.5 * support.height]
    choices = []
    for radius in (0.0, 0.072, 0.14, 0.20):
        for angle in np.linspace(0, 2 * math.pi, 8 if radius else 1, endpoint=False):
            for lift in (0.0, 0.047, 0.090):
                new = point + np.array(
                    [radius * math.cos(angle), radius * math.sin(angle), lift]
                )
                if math.dist(new[:2], aim[:2]) < 0.11:
                    continue
                try:
                    q = arm.ik(new, roll=current[-1])
                except Blocked:
                    continue
                delta = float(np.max(np.abs(q - current)))
                if delta > 0.87 or delta < 0.06:
                    continue
                if (
                    min(arm.tcp(k)[2] for k in np.linspace(current, q, 8))
                    < floor + 0.040
                ):
                    continue
                gap = optical_margin(arm, q, aim)
                cost = delta + radius * 1.1 - 6 * min(0.044, gap)
                if gap > 0.011:
                    choices.append((cost, q, gap))
    if not choices:
        raise Blocked("Landing surface occluded")
    _, pose, clearance = min(choices, key=lambda e: e[0])
    return pose, clearance
