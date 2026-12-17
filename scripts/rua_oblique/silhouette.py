"""Rigid registration between an observed flat marking and an extruded body.

Inputs are two measured boundaries projected to table coordinates. Only the
fixed camera position relative to the table and image geometry are known.
"""

from dataclasses import dataclass
from math import pi
import cv2
import numpy as np

from rua_slide.geometry import Shape, Uncertain, rotation, angle


@dataclass(frozen=True)
class Estimate:
    center: np.ndarray
    yaw: float
    height: float
    agreement: float
    support_mm: float
    alternative: float

    def body(self, template):
        r = rotation(self.yaw)
        return Shape(
            self.center.copy(),
            template.edge @ r.T,
            template.corners @ r.T,
            template.area,
        )


def supports(source, template, eye, heights):
    """Simultaneously fit the convex supports of many angle and height hypotheses."""
    theta = np.arange(-180, 180, 3) * pi / 180
    normals = np.arange(48) * (2 * pi / 48)
    unit = np.stack((np.cos(normals), np.sin(normals)), axis=1)
    observed = (source.edge @ unit.T).max(axis=0)
    r = normals[None, :] - theta[:, None]
    rotated = np.stack([np.cos(r), np.sin(r)], axis=-1)
    bounds = np.einsum("vd,ahd->ahv", template.corners, rotated).max(axis=2)
    a = heights[:, None, None] / (eye[2] - heights[:, None, None])
    center = np.zeros((len(heights), len(theta), 2))
    offset = (source.center - eye[:2]) @ unit.T
    for _ in range(5):
        bottom = bounds + center @ unit.T
        prediction = bottom + a * np.maximum(bottom + offset, 0.0)
        residual = observed - prediction
        # Least squares translation over a complete circle of unit directions.
        center += 2 * (residual @ unit) / (len(unit) * (1 + a * 0.5))
    cost = np.sqrt((residual**2).mean(axis=-1))
    out = []
    for idx in np.argsort(cost.ravel()):
        i, j = np.unravel_index(idx, cost.shape)
        if any(abs(angle(theta[j] - p[2])) < np.deg2rad(16) for p, _ in out):
            continue
        xy = source.center + center[i, j]
        out.append((np.array([*xy, theta[j], heights[i]]), float(cost[i, j])))
        if len(out) == 9:
            break
    return out


class Silhouette:
    """Compare the full non-convex outlines, measuring side faces as well."""

    def __init__(self, source, template, eye):
        self.eye = eye
        self.edges = template.corners
        self.scale = 1500.0
        radius = source.radius + 0.042
        if not np.isfinite(radius) or radius > 0.32:
            raise Uncertain("Observed region outside local area")
        self.origin = source.center - radius
        size = int(np.ceil(radius * self.scale * 2))
        self.seen = np.zeros((size, size), np.uint8)
        uv = self.uv(source.edge + source.center)
        cv2.fillPoly(self.seen, [uv], 1)
        self.area = cv2.countNonZero(self.seen)

    def uv(self, x):
        return np.rint((x - self.origin) * self.scale).astype(np.int32)

    def score(self, pose):
        x, y, a, h = pose
        if not 0.007 <= h <= 0.082:
            return 0.0
        base = self.edges @ rotation(a).T + (x, y)
        upper = base + (base - self.eye[:2]) * (h / (self.eye[2] - h))
        floor, top = self.uv(np.stack((base, upper)))
        mask = np.zeros_like(self.seen)
        cv2.fillPoly(mask, [floor], 1)
        cv2.fillPoly(mask, [top], 1)
        for j in range(len(floor)):
            cv2.fillConvexPoly(
                mask, np.array([floor[j - 1], floor[j], top[j], top[j - 1]]), 1
            )
        matched = cv2.countNonZero(cv2.bitwise_and(mask, self.seen))
        return matched / (self.area + cv2.countNonZero(mask) - matched)


def fit(source, template, eye, *, height=None):
    eye = np.asarray(eye, dtype=float)
    if eye.shape != (3,) or not np.isfinite(eye).all() or eye[2] < 0.25:
        raise Uncertain("Uncalibrated view")
    if not 0.76 < source.area / template.area < 2.7:
        raise Uncertain("Different body and mark areas")
    if height is not None and not 0.007 <= height <= 0.082:
        raise Uncertain("Height outside measurement range")
    h = np.arange(0.009, 0.080, 0.003) if height is None else np.array([height])
    render = Silhouette(source, template, eye)
    best = []
    for pose, cost in supports(source, template, eye, h):
        best.append((render.score(pose), pose, cost))
    best.sort(key=lambda p: -p[0])
    score, q, error = best[0]
    rival = max(
        (s for s, p, _ in best[1:] if abs(angle(p[2] - q[2])) > 0.35), default=0.0
    )
    # Refine heading, horizontal position and, on the first view only, height.
    for step in (0.0025, 0.0012, 0.0006):
        for _ in range(2):
            delta = np.array([step, step, step / max(template.radius, 0.04), step * 2])
            trials = []
            for direction in np.eye(4)[: 3 if height is not None else 4]:
                direction *= delta
                # A change of height also shifts the projected centre.
                direction[:2] -= direction[3] * (q[:2] - eye[:2]) / (2 * eye[2])
                for p in (q + direction, q - direction):
                    trials.append((render.score(p), p))
            value, x = max(trials, key=lambda v: v[0])
            if value <= score:
                break
            score, q = value, x
    if score < 0.77 or error > 0.009:
        raise Uncertain("No plausible full outline")
    if score - rival < 0.017:
        raise Uncertain("Ambiguous rotation")
    return Estimate(
        q[:2], float(angle(q[2])), float(q[3]), float(score), error * 1000, float(rival)
    )
