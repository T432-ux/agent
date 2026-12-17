"""Where is the visible material, relative to the pads and the previous support?

This check sees a single wrist image, current link pose, requested grip
and the previously measured target. It does not see actuator aperture, tick,
action history, instruction, task identity or success. Simulator analysis only.
"""

import cv2
import numpy as np

from rua_dojo.arm import Blocked, PAD, rz, sensors
from rua_dojo.vision import CORNERS
from .optics import wrist


def polygon(camera, item, floor, xy):
    corners = CORNERS * [item.width, item.width, item.height]
    points = corners @ rz(item.yaw).T + [*xy, floor]
    uv = camera.project(points)
    return cv2.convexHull(np.rint(uv).astype(np.int32))


def stencil(shape, hull):
    mask = np.zeros(shape, np.uint8)
    cv2.fillConvexPoly(mask, hull, 1)
    return mask


def support(mask, hue, sat, val, item, *, relative):
    n = int(mask.sum())
    if n < 64:
        raise Blocked("No separate area visible for both hypotheses")
    diff = np.abs(hue[mask].astype(float) - item.hue)
    peak = max(item.color)
    # On a warm or coloured support a broad hue window alone frequently
    # covers the table. Use the observed chroma, never a list of object names.
    chroma = 255 * (peak - min(item.color)) / max(1, peak)
    hue_span, minimum = (6, max(60, 0.6 * chroma)) if relative else (11, 70)
    likely = (
        (np.minimum(diff, 180 - diff) < hue_span)
        & (sat[mask] > minimum)
        & (val[mask] > 35)
    )
    return dict(pixels=n, hit=int(likely.sum()), share=float(likely.mean()))


def evidence(image, state, side, item, goal, *, relative=True):
    """Compare non-overlapping, interior parts of two projected silhouettes."""
    if image.shape != (480, 640, 3) or image.dtype != np.uint8:
        raise Blocked("Uncalibrated camera input")
    _, pos, hand = sensors(state, side)
    centre = pos + hand[:, 0] * PAD
    camera = wrist(state, side)
    if centre[2] <= goal.low + 0.047:
        raise Blocked("Insufficient lift geometry")
    shape = image.shape[:2]
    upper = stencil(shape, polygon(camera, item, centre[2] - goal.offset, centre[:2]))
    lower = stencil(shape, polygon(camera, item, goal.floor, item.xy))
    kernel = np.ones((9, 9), np.uint8)

    def core(a, b):
        return (cv2.erode(a, kernel) > 0) & (cv2.dilate(b, kernel) == 0)

    hsv = cv2.split(cv2.cvtColor(image, cv2.COLOR_RGB2HSV))
    held = support(core(upper, lower), *hsv, item, relative=relative)
    rest = support(core(lower, upper), *hsv, item, relative=relative)
    return dict(held=held, rest=rest, margin=held["share"] - rest["share"])


def confirms(proof):
    return proof["held"]["share"] >= 0.5 and proof["margin"] >= 0.25
