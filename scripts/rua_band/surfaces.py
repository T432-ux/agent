"""Find complete low surfaces that the existing parallel-jaw transfer can handle."""

from dataclasses import dataclass, replace
from math import dist, cos, sin, pi, remainder
import numpy as np

from catalog import Feature, clear_arm
from sensing import measure
from servo import Refusal


@dataclass(frozen=True)
class Target:
    feature: Feature
    fine: object
    coarse: object
    coverage: float

    def describe(self, table):
        return dict(
            feature=self.feature.dump(),
            fine=self.fine.public("fine", table),
            coarse=self.coarse.public("coarse", table),
            coverage=self.coverage,
        )


def low(p, table):
    if p.clipped or not (0.0165 <= p.top - table < 0.020):
        return False
    if not (0.014 <= p.width <= 0.069 and p.width <= p.length <= 0.16):
        return False
    if not np.isfinite([*p.xy, p.yaw]).all():
        return False
    # The measurement's spatial mask has its own boundary in robot metres.
    c, s = abs(cos(p.yaw)), abs(sin(p.yaw))
    dx, dy = (c * p.length + s * p.width) / 2, (s * p.length + c * p.width) / 2
    return abs(p.xy[0]) + dx < 0.416 and abs(p.xy[1]) + dy < 0.416


def coincide(a, b):
    return (
        not a.clipped
        and not b.clipped
        and dist(a.xy, b.xy) <= 0.004
        and abs(a.top - b.top) <= 0.0016
        and abs(a.length - b.length) <= 0.005
        and abs(a.width - b.width) <= 0.004
        and (
            max(a.length / a.width, b.length / b.width) < 1.13
            or abs(remainder(a.yaw - b.yaw, pi)) <= 0.11
        )
    )


def supported(frame, p):
    """Count covered cells in the interior; a circular rim is not a flat block."""
    a, b, c, d = p.box
    points = frame.points()[b:d, a:c].reshape(-1, 3)
    points = points[np.abs(points[:, 2] - p.top) < 0.0025]
    if len(points) < 45:
        return 0.0
    x, y = (points[:, :2] - p.xy).T
    u = (x * cos(p.yaw) + y * sin(p.yaw)) / p.length
    v = (-x * sin(p.yaw) + y * cos(p.yaw)) / p.width
    counts = np.histogram2d(
        u, v, bins=(8, 5), range=((-0.459, 0.459), (-0.459, 0.459))
    )[0]
    return float(np.count_nonzero(counts) / counts.size)


def extend(fine, coarse, hand, scene):
    """Return new contact labels. Nothing here can access the user's text."""
    if not (fine.step == coarse.step == scene.step):
        raise ValueError("Not simultaneous")
    scale = fine.rgb.shape[0] / coarse.rgb.shape[0]
    if not (
        scale > 1
        and np.array_equal(fine.T, coarse.T)
        and np.allclose(fine.K[:2], coarse.K[:2] * scale)
    ):
        raise ValueError("Different camera geometry")
    detail = measure(fine, 1)
    view = measure(coarse, 1)
    items = dict(scene.items)
    accepted = {}
    if abs(view.table - scene.table) > 0.002 or abs(detail.table - scene.table) > 0.002:
        return scene, accepted, view
    for p in detail.patches.values():
        if len(items) == 20:
            break
        if not low(p, scene.table) or not clear_arm(np.r_[p.xy, p.top], hand):
            continue
        if any(
            dist(p.xy, v.xy) < max(0.022, min(0.065, v.width * 0.45))
            for v in items.values()
        ):
            continue
        remaining = [
            r for r in view.patches.values() if low(r, view.table) and coincide(p, r)
        ]
        if len(remaining) != 1:
            continue
        fraction = supported(fine, p)
        if fraction < 0.84:
            continue
        k = chr(65 + len(items))
        q = Feature(
            "pinch",
            tuple(map(float, p.xy)),
            float(p.top),
            scene.table,
            float(p.length),
            float(p.width),
            float(p.yaw),
        )
        items[k] = q
        accepted[k] = Target(q, p, remaining[0], fraction)
    return replace(scene, items=items), accepted, view


def rebound(old, added):
    matches = [
        x
        for x in added.values()
        if coincide(old.fine, x.fine) and coincide(old.coarse, x.coarse)
    ]
    if len(matches) != 1:
        raise Refusal("No unique fresh low surface")
    return matches[0]
