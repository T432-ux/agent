"""Extract a moving prism and its matching flat mark from a calibrated RGB view."""

from time import monotonic_ns

import cv2
import numpy as np

from rua_dojo.arm import TABLE
from rua_dojo.vision import project
from rua_oblique.observe import ORIGIN, Reading, regions
from rua_oblique.silhouette import fit
from rua_slide.geometry import Uncertain


def masks(rgb, hue=None):
    if rgb.shape != (480, 640, 3) or rgb.dtype != np.uint8:
        raise Uncertain("Unexpected camera format")
    corners = np.array(
        [
            [x, y, TABLE]
            for x, y in (
                (-0.555, -0.318),
                (0.555, -0.318),
                (0.555, 0.30),
                (-0.555, 0.30),
            )
        ]
    )
    area = np.zeros(rgb.shape[:2], dtype=np.uint8)
    cv2.fillConvexPoly(area, np.rint(project(corners)).astype(np.int32), 1)
    visible = area.astype(bool)
    hsv = cv2.cvtColor(np.ascontiguousarray(rgb), cv2.COLOR_RGB2HSV)
    h, s, v = cv2.split(hsv)
    material = visible & (s > 78) & (v > 45) & (np.ptp(rgb, axis=2) > 31)

    def distance(center):
        return np.abs((h.astype(float) - center + 90) % 180 - 90)

    # Exclude the dominant wood colour, including shading across the work area.
    if material.sum() > 0.28 * visible.sum():
        dominant = int(np.bincount(h[material], minlength=180).argmax())
        material &= (distance(dominant) > 7) | ((v >= 210) & (distance(dominant) > 4))
    if hue is not None:
        material &= distance(hue) < 9
    neutral = visible & (s <= 49) & (v > 46)
    if neutral.sum() > 0.32 * visible.sum():
        neutral &= v < np.median(v[neutral]) * 0.75
    return material, neutral, hsv


def read(rgb, reference=None):
    begin = monotonic_ns()
    material, neutral, hsv = masks(rgb, reference.object.hue if reference else None)
    bodies = regions(material, hsv)
    marks = [reference.pad] if reference else regions(neutral, hsv)
    pairs = []
    for body in bodies:
        for mark in marks:
            try:
                pose = fit(
                    body.shape,
                    mark.shape,
                    ORIGIN,
                    height=reference.pose.height if reference else None,
                )
            except Uncertain:
                continue
            if not 0.009 <= pose.height <= 0.060:
                continue
            pairs.append((body, mark, pose))
    if len(pairs) != 1:
        raise Uncertain(
            f"Expected one complete outline pair. Found {len(bodies)} bodies, {len(marks)} marks and {len(pairs)} pairs"
        )
    return Reading(*pairs[0], (monotonic_ns() - begin) / 1e6)
