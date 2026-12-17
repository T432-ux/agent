"""A fixed RGB camera looking at a tabletop with one part and a flat matching mark."""

from dataclasses import dataclass
from time import monotonic_ns
import cv2
import numpy as np

from rua_dojo.arm import TABLE
from rua_dojo.vision import AXES, CENTRE, EYE, F, project
from rua_slide.geometry import polygon, Uncertain
from rua_oblique.silhouette import fit

ORIGIN = EYE - [0.0, 0.0, TABLE]


def plane(uv):
    rays = np.column_stack(((uv - CENTRE) / F, np.ones(len(uv)))) @ AXES.T
    if np.any(rays[:, 2] >= -0.01):
        raise Uncertain("Above the horizon")
    return ORIGIN[:2] - ORIGIN[2] * rays[:, :2] / rays[:, 2:]


def workspace():
    corners = np.array(
        [
            [x, y, TABLE]
            for x, y in [(-0.46, -0.24), (0.46, -0.24), (0.46, 0.224), (-0.46, 0.224)]
        ]
    )
    mask = np.zeros((480, 640), dtype=np.uint8)
    cv2.fillConvexPoly(mask, np.rint(project(corners)).astype(np.int32), 1)
    return mask.astype(bool)


@dataclass(frozen=True)
class Region:
    shape: object
    box: tuple
    hue: float
    pixels: int


def regions(mask, hsv):
    curves, _ = cv2.findContours(
        mask.astype("uint8"), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE
    )
    rows = []
    for contour in curves:
        area = cv2.contourArea(contour)
        if not 175 < area < 16800:
            continue
        x, y, w, h = cv2.boundingRect(contour)
        if min(w, h) < 10 or not 0.23 < w / h < 4.4:
            continue
        fill = np.zeros_like(hsv[:, :, 0])
        cv2.drawContours(fill, [contour], 0, 1, -1)
        keep = fill.astype(bool) & mask
        if keep.sum() < area * 0.7:
            continue
        # Centres of boundary pixels undershoot the physical mask by about half
        # a pixel. Interpolate the radial correction before backprojection.
        edge = contour.reshape(-1, 2).astype(float) + 0.5
        mid = edge.mean(axis=0)
        edge = mid + (edge - mid) * (1 + 1.0 / max(w, h))
        try:
            shape = polygon(plane(edge))
        except Uncertain:
            continue
        if min(shape.area, 0.04) < 0.0012:
            continue
        a = hsv[:, :, 0][keep].astype(float) * (np.pi / 90)
        hue = float(
            np.arctan2(np.mean(np.sin(a)), np.mean(np.cos(a))) * 90 / np.pi % 180
        )
        rows.append(Region(shape, (x, y, w, h), hue, int(keep.sum())))
    return sorted(rows, key=lambda r: r.pixels, reverse=True)[:6]


def masks(rgb, hue=None):
    if rgb.shape != (480, 640, 3) or rgb.dtype != np.uint8:
        raise Uncertain("Unexpected camera format")
    roi = workspace()
    hsv = cv2.cvtColor(np.ascontiguousarray(rgb), cv2.COLOR_RGB2HSV)
    h, s, v = cv2.split(hsv)
    coloured = roi & (s > 85) & (v > 49) & (np.ptp(rgb, axis=2) > 36)
    neutral = roi & (s <= 49) & (v > 42)
    if np.sum(coloured) > 0.32 * roi.sum():
        dominant = np.bincount(h[coloured], minlength=180).argmax()
        distance = np.abs((h.astype(int) - dominant + 90) % 180 - 90)
        coloured &= (distance > 13) | (v >= 200)
    if hue is not None:
        coloured &= np.abs((h.astype(float) - hue + 90) % 180 - 90) < 12
    if neutral.sum() > 0.32 * roi.sum():
        neutral &= v < np.median(v[neutral]) * 0.69
    return coloured, neutral, hsv


@dataclass(frozen=True)
class Reading:
    object: Region
    pad: Region
    pose: object
    elapsed_ms: float


def observe(rgb, previous=None):
    start = monotonic_ns()
    colour, grey, hsv = masks(rgb, previous.object.hue if previous else None)
    items = regions(colour, hsv)
    pads = [previous.pad] if previous else regions(grey, hsv)
    pairs = []
    for item in items:
        for pad in pads:
            try:
                estimate = fit(
                    item.shape,
                    pad.shape,
                    ORIGIN,
                    height=previous.pose.height if previous else None,
                )
            except Uncertain:
                continue
            pairs.append((item, pad, estimate))
    if len(pairs) != 1:
        raise Uncertain(f"Expected a unique silhouette match, found {len(pairs)}")
    return Reading(*pairs[0], (monotonic_ns() - start) * 1e-6)
