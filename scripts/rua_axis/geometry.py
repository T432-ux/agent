"""Infer a rotary axis from the visible support under an oblong grip."""

import math

import cv2
import numpy as np

from rings import circles


def locate(cloud, tab):
    """Fit the exposed perimeter of lower horizontal layers, in world metres."""
    if (
        tab.form != "tab"
        or not 0.032 <= tab.length <= 0.205
        or not 0 < tab.width <= 0.055
    ):
        return None
    points = np.asarray(cloud, dtype=float).reshape(-1, 3)
    lab = tab.top - points[:, 2]
    lower = (
        (lab >= 0.15 * tab.length)
        & (points[:, 2] > tab.level + 0.006)
        & np.isfinite(points).all(axis=1)
    )
    relevant = points[lower]
    d = relevant[:, :2] - tab.xy
    local = relevant[np.sum(d * d, axis=1) < (0.9 * tab.length) ** 2]
    if len(local) < 100:
        return None
    heights = np.round(local[:, 2] * 1000).astype(int)
    k, n = np.unique(heights, return_counts=True)
    candidates = []
    tried = []
    for j in np.argsort(-n):
        if n[j] < 80 or len(tried) >= 4:
            break
        z = k[j] * 0.001
        if any(abs(z - u) < 0.003 for u in tried):
            continue
        tried.append(z)
        sl = local[abs(local[:, 2] - z) < 0.0015]
        hull = cv2.convexHull(sl[:, :2].astype(np.float32), returnPoints=False)
        if hull is None or len(hull) < 28:
            continue
        pts = sl[hull.ravel()]
        axis = np.array([math.cos(tab.yaw), math.sin(tab.yaw)])
        for xy, r, level, arc, error in circles(
            pts, np.random.default_rng(16), count=512
        ):
            delta = xy - tab.xy
            longitudinal = float(delta @ axis)
            across = float(delta @ np.array([-axis[1], axis[0]]))
            if not (
                0.4 * tab.length < r < 0.82 * tab.length
                and abs(longitudinal) < 0.28 * tab.length
                and abs(across) < 0.2 * tab.width
                and np.linalg.norm(delta) <= 0.018
                and error < 0.0012
            ):
                continue
            candidates.append(
                dict(
                    center=xy.tolist(),
                    radius=r,
                    level=level,
                    along=longitudinal,
                    across=across,
                    arc=arc,
                    error=error,
                )
            )
    if not candidates:
        return None
    best = max(candidates, key=lambda c: (c["arc"], -c["error"]))
    if any(math.dist(best["center"], r["center"]) > 0.003 for r in candidates):
        return None
    return best


def consistent(first, second):
    if first is None or second is None:
        return False
    return (
        math.dist(first["center"], second["center"]) <= 0.003
        and abs(first["radius"] - second["radius"]) <= 0.003
        and abs(first["level"] - second["level"]) <= 0.003
    )


def orbit(xy, center, angle):
    """Rotate the present contact point about a measured pivot in the table plane."""
    x, y = np.asarray(xy) - center
    c, s = math.cos(angle), math.sin(angle)
    return np.asarray(center) + [c * x - s * y, s * x + c * y]
