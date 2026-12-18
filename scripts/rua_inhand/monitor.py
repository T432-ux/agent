"""Look before lifting, then compare two later views in the wrist frame."""

from dataclasses import asdict, dataclass
from math import isfinite

import cv2
import numpy as np

from rua_dojo.arm import Blocked
from .witness import aperture, edge


def slope(image, outline, item):
    """Fit the top silhouette of a near-square piece, excluding background joins."""
    if outline is None:
        return None
    if not (0.8 <= item.height / item.width <= 1.2):
        return None
    x0 = image.shape[1] // 2
    n = round(0.27 * outline.scale)
    h = round(0.12 * outline.scale)
    y = round(outline.top)
    if y <= h or y + h >= image.shape[0] or n >= x0:
        return None
    patch = image[y - h : y + h + 1, x0 - n : x0 + n + 1]
    hue, sat, val = cv2.split(cv2.cvtColor(patch, cv2.COLOR_RGB2HSV))
    delta = np.abs(hue.astype(np.float32) - item.hue)
    chroma = 255 * np.ptp(np.asarray(item.color, float)) / max(item.color)
    core = (
        (np.minimum(delta, 180 - delta) < 8)
        & (sat > max(68, 0.55 * chroma))
        & (val > 40)
    )
    v = core.argmax(axis=0)
    u = np.arange(-n, n + 1)
    keep = (v > 1) & (v < 2 * h - 1) & core[-1]
    if keep.mean() < 0.72 or np.ptp(u[keep]) < 1.4 * n:
        return None
    m, c = np.polyfit(u[keep], v[keep], 1)
    residual = np.abs(v[keep] - m * u[keep] - c)
    if not isfinite(m) or np.percentile(residual, 80) > 1.5:
        return None
    return round(float(m), 6)


@dataclass(frozen=True)
class Grip:
    width_error: float
    outline: object
    slope: float | None

    def dump(self):
        return asdict(self)

    @property
    def alert(self):
        return (
            self.width_error > 0.15 or self.slope is not None and abs(self.slope) > 0.07
        )


def read(image, state, side, item, command):
    if not 0 <= command <= 1:
        raise Blocked("Bad jaw command")
    outline = edge(image, state, side, item)
    return Grip(
        round(aperture(state, side) - command, 6), outline, slope(image, outline, item)
    )


def compare(before, after):
    """Separate loss of material from an apparent growth due to a changing backdrop."""
    if before.alert or after.alert:
        return "risk"
    a, b = before.outline, after.outline
    if a is None or b is None:
        return "unknown"
    vertical = (b.top - a.top) / a.scale
    shrink = (a.span - b.span) / a.scale
    if vertical > 0.035 and shrink > 0.13:
        return "risk"
    if abs(vertical) > 0.09:
        return "review"
    return "steady"
