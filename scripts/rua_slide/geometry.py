"""Measure outlines in the table plane. No simulator access or object models."""

from dataclasses import dataclass
from math import atan2, pi, sin, cos
import cv2
import numpy as np
from scipy.spatial import cKDTree


class Uncertain(ValueError):
    pass


def rotation(a):
    return np.array(((cos(a), -sin(a)), (sin(a), cos(a))))


def angle(a, period=2 * pi):
    return (a + period * 0.5) % period - period * 0.5


def polygon(points):
    p = np.ascontiguousarray(points, dtype=np.float32).reshape(-1, 2)
    if len(p) < 3 or not np.isfinite(p).all():
        raise Uncertain("Invalid contour")
    m = cv2.moments(p)
    if not 0.00065 < m["m00"] < 0.038:
        raise Uncertain("Unresolved projected area")
    center = np.array([m["m10"], m["m01"]]) / m["m00"]
    short = cv2.approxPolyDP(p, 0.0023, True).reshape(-1, 2)
    if not 3 <= len(short) <= 36:
        raise Uncertain("Contour unstable")
    return Shape(
        center, p.astype(float) - center, short.astype(float) - center, m["m00"]
    )


@dataclass(frozen=True)
class Shape:
    center: np.ndarray
    edge: np.ndarray
    corners: np.ndarray
    area: float

    @property
    def radius(self):
        return float(np.linalg.norm(self.edge, axis=1).max())

    def boundary(self, step=0.002):
        nxt = np.roll(self.edge, -1, axis=0)
        lens = np.linalg.norm(nxt - self.edge, axis=1)
        scale = np.r_[0.0, np.cumsum(lens)]
        t = np.linspace(
            0.0, scale[-1], max(48, round(scale[-1] / step)), endpoint=False
        )
        return np.stack(
            [np.interp(t, scale, np.r_[x, x[0]]) for x in self.edge.T], axis=1
        )


@dataclass(frozen=True)
class Alignment:
    gap: np.ndarray
    turn: float
    mismatch: float

    def close(self):
        return bool(np.linalg.norm(self.gap) <= 0.0055 and abs(self.turn) <= 0.102)


def register(part, mark):
    """Rotation search on arc-length samples. Prefer small motion for symmetric fits."""
    if not 0.74 < part.area / mark.area < 1.35:
        raise Uncertain("Different projected areas")
    a = part.boundary()
    b = mark.boundary()

    def losses(angles):
        c = np.cos(angles)[:, None]
        s = np.sin(angles)[:, None]
        x, y = a.T
        p = np.stack([x * c - y * s, x * s + y * c], axis=-1)
        distance = cKDTree(b).query(p)[0]
        return np.sqrt(np.mean(distance**2, axis=1))

    grid = np.deg2rad(np.arange(-180, 180, 4))
    error = losses(grid)
    minima = (error <= np.roll(error, 1)) & (error <= np.roll(error, -1))
    selected = grid[minima & (error <= error.min() + 0.001)]
    angles = angle((selected[:, None] + np.deg2rad(np.arange(-4, 4.1, 0.5))).ravel())
    val = losses(angles)
    if val.min() > 0.0048:
        raise Uncertain("No matching outline")
    index = (val + 0.00022 * np.abs(angles)).argmin()
    return Alignment(mark.center - part.center, float(angles[index]), float(val[index]))


def project(mask, camera, z):
    """Back-project the outer boundary onto a measured horizontal surface."""
    _, _, k, pose = camera
    contours, _ = cv2.findContours(
        mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE
    )
    outlines = []
    for c in contours:
        if len(c) < 20:
            continue
        uv = c.reshape(-1, 2) + 0.5
        rays = np.c_[uv, np.ones(len(uv))] @ np.linalg.inv(k).T @ pose[:3, :3].T
        if np.min(np.abs(rays[:, 2])) < 0.01:
            continue
        t = (z - pose[2, 3]) / rays[:, 2]
        if np.min(t) <= 0:
            continue
        pts = pose[:2, 3] + rays[:, :2] * t[:, None]
        try:
            outlines.append(polygon(pts))
        except Uncertain:
            continue
    if len(outlines) != 1:
        raise Uncertain("No unique connected outline")
    return outlines[0]


def measure(camera, *, need_mark=True):
    rgb, depth, k, pose = camera
    if (
        rgb.shape != (*depth.shape, 3)
        or k.shape != (3, 3)
        or pose.shape != (4, 4)
        or rgb.dtype != np.uint8
        or not np.all(np.isfinite(depth))
        or depth.min() <= 0
    ):
        raise Uncertain("Invalid exposure")
    if abs(pose[2, 2] + 1) > 0.0001:
        raise Uncertain("Expected an overhead depth view")
    z = pose[2, 3] - depth
    _, sat, value = cv2.split(cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV))
    surface = (sat > 87) & (value > 54) & (z > 0.010) & (z < 0.072)
    if surface.sum() < 100:
        raise Uncertain("Insufficient surface evidence")
    height = float(np.median(z[surface]))
    part = project(surface & (np.abs(z - height) < 0.002), camera, height)
    goal = None
    if need_mark:
        near = (sat < 40) & (np.abs(z) < 0.003)
        if near.sum() < 12000:
            raise Uncertain("Missing tabletop")
        dark = near & (value < 0.64 * np.median(value[near]))
        goal = project(dark, camera, 0.0)
    return part, goal, height


def rectangles(part):
    """Approximate an observed rectilinear footprint using parallel strips."""
    edges = np.roll(part.corners, -1, axis=0) - part.corners
    phase = 4 * np.arctan2(edges[:, 1], edges[:, 0])
    weights = np.linalg.norm(edges, axis=1) ** 2
    a = atan2(weights @ np.sin(phase), weights @ np.cos(phase)) / 4
    r = rotation(a)
    outline = part.corners @ r

    # Merge close parallel lines so a single aliased pixel does not make a sliver.
    def knots(values):
        groups = []
        for x in sorted(values):
            if not groups or x - groups[-1][0] > 0.0048:
                groups.append([])
            groups[-1].append(x)
        return [float(np.mean(g)) for g in groups]

    xs = knots(outline[:, 0])
    ys = knots(outline[:, 1])
    poly = outline.astype(np.float32)
    cells = []
    for x0, x1 in zip(xs, xs[1:]):
        for y0, y1 in zip(ys, ys[1:]):
            if cv2.pointPolygonTest(poly, ((x0 + x1) / 2, (y0 + y1) / 2), False) < 0:
                continue
            cells.append([x0, y0, x1, y1])
    for axis in (1, 0):
        merged = []
        for cell in cells:
            for e in merged:
                if (
                    all(e[k] == cell[k] for k in (1 - axis, 3 - axis))
                    and e[axis + 2] == cell[axis]
                ):
                    e[axis + 2] = cell[axis + 2]
                    break
            else:
                merged.append(cell.copy())
        cells = merged
    area = sum((x1 - x0) * (y1 - y0) for x0, y0, x1, y1 in cells)
    if not 0.78 < area / part.area < 1.22 or len(cells) > 10:
        raise Uncertain("Poor fit to measured surface")
    return a, [
        (r @ np.array([(x0 + x1) / 2, (y0 + y1) / 2]), (x1 - x0) / 2, (y1 - y0) / 2)
        for x0, y0, x1, y1 in cells
    ]
