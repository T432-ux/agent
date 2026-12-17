"""Recover washed-out, bright faces without changing the raw image seen by the model."""

from dataclasses import replace
import math

import cv2
import numpy as np
from rua_dojo import vision
from rua_dojo.arm import TABLE, Blocked


def highlights(rgb):
    """Stretch chroma in bright regions while preserving each pixel's peak value.

    Dark surfaces, already saturated regions and near neutrals stay fixed.
    The bounds are independent of the hue and the requested object.
    """
    _, s, v = cv2.split(cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV))
    pale = (v >= 185) & (s >= 45) & (s < 98)
    if not pale.any():
        return rgb
    high = v[pale].astype(np.int16)[:, None]
    diff = high - rgb[pale]
    result = rgb.copy()
    result[pale] = np.clip(high - 2 * diff, 0, 255).astype(np.uint8)
    return result


def refit(rgb, patch, base):
    """Test an alternative fit that includes pixels clipped by the proposal mask.

    Keep the local hypothesis only when one contiguous, better fitting contour
    overlaps the original measurement. Never introduce an extra object.
    """
    if patch.residual < 0.68 and patch.height >= 0.020:
        return patch
    u, v, w, h = patch.box
    margin = max(w, h) // 2 + 5
    x, y = max(0, u - margin), max(0, v - margin)
    cropped = rgb[y : v + h + margin, x : u + w + margin]
    hue, sat, value = cv2.split(cv2.cvtColor(cropped, cv2.COLOR_RGB2HSV))
    delta = np.abs((hue.astype(float) - patch.hue + 90) % 180 - 90)
    mask = (delta < 6) & (sat >= 40) & ((value >= 175) | (sat > 205))
    _, labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), 8)
    valid = []
    for j, (i, t, a, b, n) in enumerate(stats[1:].tolist(), 1):
        if not patch.pixels * 0.88 <= n <= min(3 * patch.pixels, 4600):
            continue
        if i == 0 or t == 0 or i + a == cropped.shape[1] or t + b == cropped.shape[0]:
            continue
        part = labels == j
        if (
            np.count_nonzero(part[v - y : v - y + h, u - x : u - x + w])
            < 0.75 * patch.pixels
        ):
            continue
        hull = cv2.convexHull(cv2.findNonZero(part.astype(np.uint8)))
        if cv2.contourArea(hull) > n * 1.35:
            continue
        xy, width, height, yaw, error = vision.fit(hull.reshape(-1, 2) + [x, y], base)
        if (
            math.dist(patch.xy, xy) > 0.019
            or abs(xy[0]) > 0.46
            or abs(xy[1]) > 0.26
            or error >= min(patch.residual - 0.12, 0.68)
            or not 0.020 <= height <= 0.105
        ):
            continue
        valid.append(
            replace(
                patch,
                xy=xy,
                width=width,
                height=height,
                yaw=yaw,
                residual=error,
                box=(x + i, y + t, a, b),
                pixels=n,
            )
        )
    return valid[0] if len(valid) == 1 else patch


def detect(rgb):
    return {k: refit(rgb, p, TABLE) for k, p in vision.detect(rgb).items()}


def remeasure(rgb, expected, base=TABLE, limit=0.038):
    current = vision.remeasure(rgb, expected, base, limit)
    updated = refit(rgb, current, base)
    if math.dist(updated.xy, expected.xy) >= limit:
        raise Blocked("Refined object not at expected location")
    return updated
