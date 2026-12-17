"""Estimate protruding pulls from dense RGB-D, independently of the request.

A pull must visibly stand away from a vertical face. The outward normal, span,
height and stand-off come from the current exposure, not a fixture model.
"""

from dataclasses import asdict, dataclass
import math

import cv2
import numpy as np


@dataclass(frozen=True)
class Pull:
    xyz: tuple
    normal: tuple
    length: float
    radius: float
    gap: float
    face: float
    breadth: float

    def dump(self):
        return asdict(self)


def components(points, cell=0.002):
    """Group samples that are connected after orthogonal projection."""
    if len(points) == 0:
        return
    ij = np.rint((points - points.min(axis=0)) / cell).astype(int)
    grid = np.zeros(tuple(ij.max(axis=0) + 3), np.uint8)
    grid[tuple(ij.T)] = 1
    count, mask = cv2.connectedComponents(cv2.dilate(grid, np.ones((2, 2), np.uint8)))
    who = mask[tuple(ij.T)]
    for j in range(1, count):
        take = who == j
        if take.sum() >= 60:
            yield take


def scan(cloud, table):
    # Horizontal pull on a vertical panel. A panel almost parallel to the
    # camera rays cannot support this one-view estimate.
    sample = cloud[::2, ::2]
    normal = np.cross(
        np.roll(sample, 1, 0) - np.roll(sample, -1, 0),
        np.roll(sample, 1, 1) - np.roll(sample, -1, 1),
    )
    normal /= np.linalg.norm(normal, axis=-1, keepdims=True) + 1e-12
    valid = (
        (np.abs(sample[:, :, :2]).max(axis=2) < 0.44)
        & (sample[:, :, 2] > table + 0.008)
        & (sample[:, :, 2] < table + 0.32)
    )
    points, normals = sample[valid], normal[valid]
    for axis in (0, 1):
        along = 1 - axis
        vertical = points[np.abs(normals[:, axis]) > 0.985]
        # This estimator supports approximately axis-aligned panels. The
        # face must occupy a substantial range of both height and width.
        values, counts = np.unique(
            np.rint(vertical[:, axis] * 500).astype(int), return_counts=True
        )
        seen = []
        for i in np.argsort(-counts):
            if counts[i] < 180:
                break
            a = float(values[i] / 500)
            if any(abs(a - old) < 0.006 for old in seen):
                continue
            seen.append(a)
            plane = vertical[abs(vertical[:, axis] - a) < 0.0035]
            face = float(np.median(plane[:, axis]))
            lo, hi = np.percentile(plane[:, along], [0.5, 99.5])
            if hi - lo < 0.105 or np.ptp(plane[:, 2]) < 0.036:
                continue
            for sign in (-1, 1):
                rel = (points[:, axis] - face) * sign
                strip = points[(rel > 0.012) & (rel < 0.050)]
                strip = strip[
                    (strip[:, along] > lo - 0.03) & (strip[:, along] < hi + 0.03)
                ]
                for take in components(strip[:, [along, 2]], cell=0.0025):
                    xyz = strip[take]
                    if len(xyz) < 120:
                        continue
                    h0, h1 = np.percentile(xyz[:, 2], [1, 99])
                    u0, u1 = np.percentile(xyz[:, along], [0.5, 99.5])
                    r = (h1 - h0) * 0.5
                    length = u1 - u0
                    if not (
                        0.0045 < r < 0.012
                        and 0.052 < length < 0.18
                        and length > 4.5 * r
                    ):
                        continue
                    distance = (xyz[:, axis] - face) * sign
                    reach = float(np.percentile(distance, 99))
                    stand = reach - r
                    # Ignore fasteners when fitting the cross section. Require
                    # curvature and both ends of a real horizontal grasp band.
                    radial = np.hypot(distance - stand, xyz[:, 2] - (h0 + h1) / 2)
                    out = distance > stand - 0.002
                    if not (0.008 < reach - 2 * r < 0.032 and out.sum() >= 75):
                        continue
                    if np.median(abs(radial[out] - r)) > 0.0022:
                        continue
                    bins = np.histogram(xyz[out, along], 10, range=(u0, u1))[0]
                    if (bins > 2).sum() < 9:
                        continue
                    middle = (u0 + u1) / 2
                    z = (h0 + h1) / 2
                    behind = plane[
                        (abs(plane[:, along] - middle) < 0.115)
                        & (abs(plane[:, 2] - z) < 0.026)
                    ]
                    if len(behind) < 80:
                        continue
                    center = [None, None, float(z)]
                    center[axis] = float(face + sign * stand)
                    center[along] = float(middle)
                    yield Pull(
                        tuple(center),
                        tuple(int(k == axis) * sign for k in range(2)),
                        float(length),
                        float(r),
                        float(reach - 2 * r),
                        face,
                        float(hi - lo),
                    )


def measure_pulls(cloud, table):
    kept = []
    for item in sorted(scan(cloud, table), key=lambda r: -r.length):
        if not any(math.dist(r.xyz, item.xyz) < 0.025 for r in kept):
            kept.append(item)
    return sorted(kept, key=lambda r: -r.xyz[2])
