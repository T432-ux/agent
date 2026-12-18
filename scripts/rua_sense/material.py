"""Wrist-relative optical flow over a solid surface, checked in both directions."""

import cv2
import numpy as np

from rua_dojo.arm import PAD, sensors
from rua_parallax.optics import wrist


def track(before, after, uv, scale):
    x, y = map(round, uv)
    w, h = round(0.44 * scale), round(0.69 * scale)
    if min(w, h) < 12 or x < w or x + w >= 640 or y < h or y + h >= 480:
        return dict(steady=False, reason="outside")
    prev = cv2.cvtColor(before, cv2.COLOR_RGB2GRAY)
    curr = cv2.cvtColor(after, cv2.COLOR_RGB2GRAY)
    roi = np.zeros_like(prev)
    roi[y - h : y + h, x - w : x + w] = 255
    start = cv2.goodFeaturesToTrack(prev, 150, 0.005, 5, blockSize=5, mask=roi)
    if start is None or len(start) < 16:
        return dict(steady=False, reason="texture")

    def follow(a, b, points):
        return cv2.calcOpticalFlowPyrLK(
            a, b, points, None, winSize=(17, 17), maxLevel=2
        )

    def displacement(a, b):
        return np.linalg.norm(a - b, axis=2)

    end, sa, err = follow(prev, curr, start)
    back, sb, _ = follow(curr, prev, end)
    keep = (
        (sa > 0)
        & (sb > 0)
        & (displacement(back, start) < 1.2)
        & (displacement(end, start) < 0.08 * scale)
        & (err < 20)
    ).ravel()
    n = int(keep.sum())
    if n < 16 or n < 0.12 * len(start):
        return dict(steady=False, reason="support", matched=n, total=len(start))
    a, b = start[keep, 0].astype(float), end[keep, 0].astype(float)
    delta = b - a
    # Fit an in-plane rotation, scale and translation with bounded influence.
    matrix = np.zeros((n, 2, 4))
    matrix[:, :, 0] = a - [x, y]
    matrix[:, :, 1] = (a - [x, y])[:, ::-1] * [-1, 1]
    matrix[:, :, 2:] = np.eye(2)
    weights = np.ones(n)
    for _ in range(4):
        theta = np.linalg.lstsq(
            (weights[:, None, None] * matrix).reshape(-1, 4),
            (weights[:, None] * delta).reshape(-1),
            rcond=None,
        )[0]
        res = np.linalg.norm(delta - matrix @ theta, axis=1)
        weights = np.minimum(1, 1.5 / np.maximum(0.01, res))
    inliers = res <= 3
    if inliers.sum() < 14:
        return dict(steady=False, reason="rigidity", matched=n, total=len(start))
    dx, dy = np.ptp(a[inliers], axis=0) / scale
    growth, angle, tx, ty = theta
    travel = np.hypot(tx, ty) / scale
    valid = (
        dx > 0.55
        and dy > 0.29
        and travel < 0.055
        and abs(angle) < 0.055
        and abs(growth) < 0.050
        and inliers.mean() >= 0.68
    )
    return dict(
        steady=bool(valid),
        matched=n,
        total=len(start),
        inliers=int(inliers.sum()),
        span=[round(float(dx), 4), round(float(dy), 4)],
        scale=round(float(growth), 6),
        angle=round(float(angle), 6),
        shift=round(float(travel), 6),
    )


def review(near, other, leg):
    side = leg.arm.side
    state = near["state"]
    _, pos, rot = sensors(state, side)
    centre = pos + PAD * rot[:, 0]
    camera = wrist(state, side)
    scale = (
        leg.source.width
        * camera.focal
        / float((centre - camera.eye) @ camera.basis[:, 2])
    )
    key = "cam_" + side + "_wrist"
    return track(
        near["vision"][key]["color"],
        other["vision"][key]["color"],
        camera.project(centre),
        scale,
    )
