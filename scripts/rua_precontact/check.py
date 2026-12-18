"""Compare public wrist RGB gradients to the measured target's silhouette."""

import cv2
import numpy as np
from rua_dojo.arm import Blocked
from rua_parallax.grip import polygon
from rua_parallax.optics import wrist


def contact_check(rgb, hull):
    if (
        rgb.dtype != np.uint8
        or rgb.shape != (480, 640, 3)
        or hull.ndim != 2
        or hull.shape[1] != 2
        or len(hull) < 3
        or not np.isfinite(hull).all()
    ):
        raise Blocked("No calibrated wrist projection")
    # Test long silhouette edges. Sample the inner 74% of each side to
    # tolerate round corners. Require a coherent offset across the side.
    limits = np.ptp(hull, axis=0)
    size = int(min(limits))
    if not 45 <= size <= 190:
        return False, [], []
    blur = cv2.GaussianBlur(rgb, (5, 5), 0.97)
    dx = cv2.Sobel(blur, cv2.CV_32F, 1, 0, scale=0.25)
    dy = cv2.Sobel(blur, cv2.CV_32F, 0, 1, scale=0.25)
    pick = (dx**2 + dy**2).argmax(axis=2, keepdims=True)
    dx, dy = [np.take_along_axis(a, pick, axis=2)[:, :, 0] for a in (dx, dy)]
    # Select the channel with most gradient energy at each sample.
    rows = []
    for a, b in zip(hull, np.roll(hull, 1, axis=0), strict=True):
        length = np.linalg.norm(b - a)
        if length < size * 0.44:
            continue
        tangent = (b - a) / length
        normal = tangent[::-1] * [1, -1]
        centre = (a + b) / 2
        along = np.linspace(-0.37, 0.37, 31) * length
        d = round(0.083 * size) + 2
        offsets = np.arange(-d, d + 1)
        x, y = (
            np.rint(
                centre[None, None, :]
                + along[None, :, None] * tangent
                + offsets[:, None, None] * normal
            )
            .astype(int)
            .transpose(2, 0, 1)
        )
        if x.min() < 1 or x.max() > 638 or y.min() < 1 or y.max() > 478:
            return False, [], []
        power = dx[y, x] ** 2 + dy[y, x] ** 2
        val = normal[0] * dx[y, x] + normal[1] * dy[y, x]
        good = (power > 13**2) & (val**2 > 0.83 * power)
        score = cv2.dilate(good.astype(np.uint8), np.ones((5, 1), np.uint8)).mean(
            axis=1
        )
        peak = int(score.argmax())
        rows.append((float(score[peak]), int(offsets[peak])))
    levels = [r[0] for r in rows]
    return (
        len(rows) >= 3 and sum(a >= 0.60 for a in levels) >= 3,
        [int(100 * y) for y in levels],
        [s[1] for s in rows],
    )


def measure(obs, leg):
    side = leg.arm.side
    camera = wrist(obs["state"], side)
    src = leg.source
    boundary = polygon(camera, src, leg.pick.floor, src.xy).reshape(-1, 2)
    rgb = obs["vision"]["cam_" + side + "_wrist"]["color"]
    accepted, levels, shifts = contact_check(rgb, boundary)
    return dict(
        hull=boundary.tolist(),
        visible_percent=levels,
        offsets=shifts,
        confirmed=accepted,
    )
