"""Estimate low round controls from public head RGB and a table calibration."""

from dataclasses import dataclass, asdict
from math import hypot

import cv2
import numpy as np

from rua_dojo.arm import Blocked, TABLE, wrap
from rua_dojo.vision import contours, surface


@dataclass(frozen=True)
class Cap:
    box: tuple
    centre: tuple
    xy: tuple
    hue: float
    diameter: float
    area: int
    fit: float

    def dump(self):
        return asdict(self)


def locate(rgb):
    """Candidates label geometry. Only the language decision can request a tap."""
    if rgb.shape != (480, 640, 3) or rgb.dtype != np.uint8:
        raise Blocked("Unexpected camera")
    items = []
    for hull, box, n, hue, _ in contours(rgb):
        u, v, w, h = box
        if (
            len(hull) < 7
            or not 0.56 <= h / w <= 1.42
            or min(w, h) < 10
            or not 0.6 <= n / (h * w) <= 0.9
        ):
            continue
        center, axes, angle = cv2.fitEllipse(hull.astype(np.float32))
        if min(axes) < 8 or max(axes) / min(axes) > 1.52:
            continue
        a = np.radians(angle)
        rot = np.array([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]])
        r = np.linalg.norm((hull - center) @ rot * 2 / axes, axis=1)
        err = float(np.sqrt(np.mean((r - 1) ** 2)))
        # Reject rectangular faces, clipped highlights and elongated handles.
        if (
            err > 0.095
            or abs(center[0] - u - w / 2) > 2.5
            or abs(center[1] - v - h / 2) > 2.5
        ):
            continue
        plane = TABLE + 0.035
        xy = surface(np.array(center) + 0.5, plane)
        diameter = float(
            np.linalg.norm(
                surface([u, v + h / 2], plane) - surface([u + w, v + h / 2], plane)
            )
        )
        if not 0.026 <= diameter <= 0.097 or abs(xy[0]) > 0.47 or abs(xy[1]) > 0.26:
            continue
        items.append(
            Cap(
                box,
                tuple(map(float, center)),
                tuple(map(float, xy)),
                float(hue),
                diameter,
                n,
                err,
            )
        )
    items = sorted(items, key=lambda x: x.area, reverse=True)[:10]
    items.sort(key=lambda x: x.centre)
    return {chr(65 + i): item for i, item in enumerate(items)}


def recover(original, items):
    near = [
        s
        for s in items.values()
        if abs(wrap(s.hue - original.hue, 180)) <= 10
        and hypot(s.xy[0] - original.xy[0], s.xy[1] - original.xy[1])
        < min(0.018, 0.29 * original.diameter)
        and 0.79 <= s.diameter / original.diameter <= 1.24
    ]
    if len(near) != 1:
        raise Blocked("Control absent or ambiguous in new view")
    return near[0]


def observe(rgb, target):
    """Visible rim in the original, fixed camera crop. No use of task state."""
    u, v, w, h = target.box
    margin = 8
    x, y = max(0, u - margin), max(0, v - margin)
    hsv = cv2.cvtColor(
        np.ascontiguousarray(rgb[y : v + h + margin, x : u + w + margin]),
        cv2.COLOR_RGB2HSV,
    )
    hue, sat, val = cv2.split(hsv)
    mask = (
        (abs((hue.astype(float) - target.hue + 90) % 180 - 90) < 8)
        & (sat >= 122)
        & (val > 62)
    )
    # Exclude the table when its hue is close to the face. Only keep pixels
    # brighter or more saturated than the surrounding material.
    border = np.zeros_like(mask)
    border[:3, :] = border[-3:, :] = border[:, :3] = border[:, -3:] = True
    if mask[border].mean() > 0.14:
        mask &= (sat.astype(float) > np.percentile(sat[border], 80) + 18) | (
            val.astype(float) > np.percentile(val[border], 85) + 18
        )
    ys, xs = np.nonzero(mask)
    if len(xs) < 0.10 * target.area:
        return dict(status="hidden", pixels=len(xs))
    return dict(
        status="visible",
        pixels=len(xs),
        median=[float(np.median(xs) + x), float(np.median(ys) + y)],
        edges=[
            int(xs.min() + x),
            int(xs.max() + x),
            int(ys.min() + y),
            int(ys.max() + y),
        ],
    )
