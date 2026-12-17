"""Measure tilted support surfaces and narrow-neck profiles in one RGB-D exposure."""

from dataclasses import dataclass
from math import asin, degrees
import cv2
import numpy as np

from servo import Refusal

Z = np.array([0.0, 0.0, 1.0])


@dataclass(frozen=True)
class Slope:
    middle: tuple
    normal: tuple
    uphill: tuple
    span: float
    depth: float
    rmse: float
    density: float

    @property
    def angle(self):
        return degrees(asin(self.uphill[2]))

    @property
    def foot(self):
        return np.asarray(self.middle) - np.asarray(self.uphill) * 0.5 * self.depth

    @property
    def parallel(self):
        return np.cross(self.uphill, self.normal)


def normalize(v):
    length = float(np.linalg.norm(v))
    if not np.isfinite(length) or length < 1e-8:
        raise Refusal("Degenerate axis")
    return v / length


def fit(points):
    """Fit a broad planar patch, then measure it in its own gravity basis."""
    cloud = points
    if len(cloud) < 120:
        return None
    for _ in range(3):
        center = np.median(cloud, axis=0)
        x = cloud - center
        _, vectors = np.linalg.eigh(x.T @ x)
        n = vectors[:, 0]
        n *= 1 if n[2] >= 0 else -1
        keep = abs((points - center) @ n) < 0.005
        if keep.sum() < 0.87 * len(points):
            return None
        cloud = points[keep]
    if not 0.55 < n[2] < 0.958:
        return None
    rise = normalize(Z - n * n[2])
    side = np.cross(rise, n)
    a = cloud @ rise
    b = cloud @ side
    c = cloud @ n
    low, high = np.percentile(a, [0.6, 99.4])
    left, right = np.percentile(b, [0.6, 99.4])
    wide = right - left
    depth = high - low
    if not (0.107 <= depth <= 0.36 and 0.115 <= wide <= 0.46):
        return None
    median = np.median(c)
    mid = (low + high) / 2 * rise + (left + right) / 2 * side + median * n
    rms = np.sqrt(np.mean((c - median) ** 2))
    cover = np.histogram2d(a, b, (10, 14), range=((low, high), (left, right)))[0]
    density = np.mean(cover > 0)
    if rms > 0.0035 or density < 0.78:
        return None
    return Slope(
        *[tuple(map(float, z)) for z in (mid, n, rise)],
        float(wide),
        float(depth),
        float(rms),
        float(density),
    )


def slopes(xyz, table):
    """Group by observed surface normal before fitting. Keep all suitable faces."""
    stride = max(1, round(xyz.shape[0] / 672))
    q = xyz[::stride, ::stride]
    s = q[1:-1, 1:-1]
    side = q[1:-1, 2:] - q[1:-1, :-2]
    front = q[2:, 1:-1] - q[:-2, 1:-1]
    normals = np.cross(side, front)
    size = np.linalg.norm(normals, axis=2)
    cosine = abs(normals[:, :, 2]) / np.maximum(size, 1e-12)
    use = (
        (np.abs(s[:, :, :2]).max(axis=2) < 0.48)
        & (s[:, :, 2] > table + 0.025)
        & (s[:, :, 2] < table + 0.45)
        & (cosine > 0.48)
        & (cosine < 0.97)
        & (size > 5e-7)
        & (size < 0.00012)
    )
    count, labels, stats, _ = cv2.connectedComponentsWithStats(use.astype(np.uint8), 8)
    result = []
    for j in range(1, count):
        if stats[j, 4] < 200:
            continue
        wall = fit(s[labels == j])
        if wall:
            result.append(wall)
    return sorted(result, key=lambda r: -r.middle[2])


@dataclass(frozen=True)
class Shaft:
    origin: tuple
    radius: float
    height: float
    neck: float
    grab: float


def measure_body(xyz, table, part):
    height = part.top - table
    if (
        part.form != "stem"
        or not 0.11 < height < 0.27
        or not 0.009 < part.width <= 0.033
        or part.length > part.width * 1.4
    ):
        raise Refusal("Need an exposed slender, round upper section")
    cloud = xyz.reshape(-1, 3)
    offset = cloud[:, :2] - part.xy
    radius = np.linalg.norm(offset, axis=1)
    z = cloud[:, 2] - table

    def band(a, b):
        mask = (radius < 0.046) & (a < z) & (z < b)
        if mask.sum() < 25:
            raise Refusal("Insufficient profile evidence")
        sample = radius[mask]
        if np.ptp(np.percentile(sample, [10, 90])) > 0.007:
            raise Refusal("Unresolved contact profile")
        return float(np.median(sample))

    base = band(height * 0.14, height * 0.33)
    neck = band(height - 0.039, height - 0.023)
    if not 0.012 < base < 0.037 or not 0.005 < neck < 0.017 or not neck + 0.003 < base:
        raise Refusal("No resolved stable radius and closing band")
    return Shaft(tuple(part.xy), base, float(height), neck, float(height - 0.031))
