"""Causal X5 wrist observation. Works in the instantaneous tool frame.

No task identity, scene file, target pose, reward, eventual contact or simulator
object coordinates are available here. The visual cue is a change of apparent
boundary relative to the closed hand, not an estimate of world displacement.
"""

from dataclasses import dataclass
from math import isfinite

import cv2
import numpy as np

from rua_dojo.arm import PAD, SIDES, Blocked, sensors
from rua_parallax.optics import wrist


def aperture(state, side):
    if side not in SIDES:
        raise Blocked("Unknown hand")
    raw = state[side + "_ee_joint_state"]
    if len(raw) != 1 or not 0 <= float(raw[0]) <= 1.05:
        raise Blocked("Invalid gripper state")
    return float(raw[0])


@dataclass(frozen=True)
class Edge:
    top: float
    span: float
    support: int
    scale: float


def edge(image, state, side, item):
    """Trace the contiguous material surrounding the projected fingertip axis.

    A strip of central columns suppresses the fingers and the visible table.
    Unsupported, clipped or weakly coloured objects are explicitly unmeasured.
    """
    if image.shape != (480, 640, 3) or image.dtype != np.uint8:
        raise Blocked("Uncalibrated image")
    if not isfinite(item.width) or not 0.02 <= item.width <= 0.08:
        raise Blocked("Unmeasured width")
    _, pos, frame = sensors(state, side)
    camera = wrist(state, side)
    centre = pos + PAD * frame[:, 0]
    uv = camera.project(centre)
    depth = float((centre - camera.eye) @ camera.basis[:, 2])
    size = item.width * camera.focal / depth
    x, y = map(round, uv)
    color = np.asarray(item.color, dtype=float)
    if color.shape != (3,) or not (
        np.isfinite(color).all() and np.all((0 <= color) & (color <= 255))
    ):
        raise Blocked("Invalid appearance")
    if np.ptp(color) < 65 or not isfinite(item.hue) or not 0 <= item.hue < 180:
        return None
    left = max(0, x - round(size * 0.95))
    right = min(640, x + round(size * 0.95) + 1)
    stop = max(0, y - round(size * 1.1))
    hue, sat, val = cv2.split(
        cv2.cvtColor(image[stop : y + 1, left:right], cv2.COLOR_RGB2HSV)
    )
    distance = np.abs(hue.astype(np.float32) - item.hue)
    visible = (
        (np.minimum(distance, 180 - distance) < 8)
        & (sat > max(68, 0.55 * 255 * np.ptp(color) / color.max()))
        & (val > 40)
    )
    mask = cv2.morphologyEx(
        visible.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8)
    )
    col = np.rint(np.linspace(x - 0.16 * size, x + 0.16 * size, 21)).astype(int) - left
    stripe = mask[::-1, col]
    missing = stripe == 0
    heights = np.argmax(missing, axis=0)
    keep = heights[(heights > 0.16 * size) & missing.any(axis=0)]
    if (
        len(keep) < 14
        or np.percentile(keep, 80) - np.percentile(keep, 20) > size * 0.095
    ):
        return None
    first = float(y + 1 - np.median(keep))
    # Width through the visible interior, relative to the camera's central ray.
    cross = mask[round(0.45 * first + 0.55 * y) - stop]
    lo = cross[: x - left + 1][::-1] == 0
    hi = cross[x - left :] == 0
    if not (lo.any() and hi.any()):
        return None
    span = int(np.argmax(hi)) + int(np.argmax(lo)) - 1
    if not 0.48 * size < span < 1.6 * size:
        return None
    return Edge(first, float(span), len(keep), round(size, 5))


@dataclass(frozen=True)
class Watch:
    open_error: float
    anchor: Edge | None

    @classmethod
    def begin(cls, grip, commanded, anchor):
        if not 0.0 <= commanded <= 1.0 or not 0.0 <= grip <= 1.05:
            raise Blocked("Invalid aperture")
        return cls(float(grip - commanded), anchor)

    def inspect(self, now):
        delta = width = None
        if self.anchor is not None and now is not None:
            delta = (now.top - self.anchor.top) / self.anchor.scale
            width = (now.span - self.anchor.span) / self.anchor.scale
        gap = self.open_error > 0.15
        motion = delta is not None and (abs(delta) > 0.09 or abs(width) > 0.13)
        return dict(
            opening_error=round(self.open_error, 6),
            displacement=round(delta, 6) if delta is not None else None,
            width_change=round(width, 6) if width is not None else None,
            aperture_alert=bool(gap),
            visual_alert=bool(motion),
            status="risk"
            if gap or motion
            else ("unknown" if delta is None else "steady"),
        )
