"""Reacquire a previously observed rigid part at the next support height."""

from dataclasses import replace
import math

import numpy as np
from rua_dojo.arm import Blocked, TABLE, wrap
from .outline import align, image_fields, patch, rate


def agrees(old, new):
    # Allow a common brightness change without treating every neutral as black.
    a, b = np.asarray(old.color, float), np.asarray(new.color, float)
    delta = a - b
    return abs(delta.mean()) <= 70 and np.ptp(delta) <= 57


def fresh(rgb, expected, base=TABLE, *, travel=0.015):
    if not (
        0.020 <= expected.width <= 0.080
        and TABLE - 0.001 <= base <= TABLE + 0.25
        and 0 < travel <= 0.035
    ):
        raise Blocked("Unsupported support geometry")
    field, _ = image_fields(rgb)
    delta = min(0.008, travel * 0.6)
    initial = np.array(
        [
            [
                expected.xy[0] + i * delta,
                expected.xy[1] + j * delta,
                expected.width,
                expected.yaw + da,
            ]
            for i in (0, -1, 1)
            for j in (0, -1, 1)
            for da in (0.0, -0.25, 0.25)
        ]
    )
    for span in (4, 4, 3, 2, 1):
        align(field, initial, base, span)
        # A release can change pose, not the size of a rigid object.
        initial[:, 2] = expected.width
    quality, share = rate(field, initial, base)
    distances = np.linalg.norm(initial[:, :2] - expected.xy, axis=1)
    score = quality + 0.3 * share - 3 * distances
    good = []
    for j in np.argsort(-score):
        if distances[j] > travel or quality[j] < 0.47 or share[j] < 0.56:
            continue
        if good and score[good[0][0]] - score[j] > 0.050:
            break
        p = patch(rgb, initial[j], base, quality[j])
        if not agrees(expected, p):
            continue
        if good:
            ref = good[0][1]
            if (
                math.dist(p.xy, ref.xy) > min(0.009, 0.28 * p.width)
                or abs(wrap(p.yaw - ref.yaw, math.pi / 2)) > 0.48
            ):
                raise Blocked("More than one plausible landing pose")
        good.append((j, p))
    if not good:
        raise Blocked("No current contour with matching appearance")
    # Avoid a walk in the reference colour over a long handoff chain.
    return replace(good[0][1], color=expected.color, hue=expected.hue)
