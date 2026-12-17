"""Metric stereo from two measured wrist poses and an approximate region of interest.

There is no simulator depth input. A view pair is accepted only with a lateral
translation, visibility in both RGB frames and consistent disparities.
"""

from dataclasses import dataclass
import math

import cv2
import numpy as np

from rua_dojo.arm import Blocked, TABLE
from rua_dojo.vision import CENTRE, project
from rua_parallax.optics import wrist

SIZE = (640, 480)
FOCAL = 404.0


def intrinsic(centre, f):
    x, y = centre
    return np.array(((f, 0, x), (0, f, y), (0, 0, 1.0)))


@dataclass(frozen=True)
class Pair:
    reference: np.ndarray
    basis: np.ndarray
    baseline: float
    principal: np.ndarray
    left: np.ndarray
    right: np.ndarray

    def maps(self, camera):
        # Rotation-only homography. Preserve each physical lens centre.
        orig = intrinsic(CENTRE, camera.focal)
        target = intrinsic(self.principal, FOCAL)
        return target @ self.basis.T @ camera.basis @ np.linalg.inv(orig)

    def image(self, rgb, index):
        matrix = (self.left, self.right)[index]
        if rgb.shape != (480, 640, 3) or rgb.dtype != np.uint8:
            raise Blocked("Expected calibrated wrist RGB")
        image = cv2.warpPerspective(rgb, matrix, SIZE, flags=cv2.INTER_LINEAR)
        # Exclude the part of an open wrist view occupied by the hand.
        ok = np.zeros(rgb.shape[:2], np.uint8)
        ok[6:250, 6:-6] = 1
        ok[244:-6, 145:495] = 1
        mask = cv2.warpPerspective(ok, matrix, SIZE, flags=cv2.INTER_NEAREST)
        mask = cv2.erode(mask, np.ones((7, 7), np.uint8))
        return image, mask > 0

    def xyz(self, uv, disparity):
        if not np.isfinite(disparity).all() or np.any(disparity <= 0):
            raise Blocked("Non-positive disparity")
        optical = np.column_stack([uv - self.principal, np.full(len(uv), FOCAL)])
        return self.reference + (self.baseline / disparity[:, None]) * (
            optical @ self.basis.T
        )


def rectification(left, right, target):
    delta = right.eye - left.eye
    gap = float(np.linalg.norm(delta))
    if not 0.042 <= gap <= 0.114 or abs(delta[2]) > 0.005:
        raise Blocked("Insufficient lateral motion")
    across = delta / gap
    z = np.array([0.0, 0.0, -1.0])
    y = np.cross(z, across)
    y /= np.linalg.norm(y)
    basis = np.column_stack([across, y, np.cross(across, y)])
    q = (np.asarray(target) - (left.eye + right.eye) * 0.5) @ basis
    if not np.isfinite(q).all() or not 0.135 <= q[2] <= 0.4:
        raise Blocked("Unsupported range")
    centre = CENTRE - FOCAL * q[:2] / q[2]
    for cam in (left, right):
        uv = cam.project(target)
        if not (86 < uv[0] < 554 and 40 < uv[1] < 286) or cam.basis[2, 2] > -0.84:
            raise Blocked("Target outside the common view")
    pair = Pair(left.eye, basis, gap, centre, None, None)
    return Pair(left.eye, basis, gap, centre, pair.maps(left), pair.maps(right))


def solve(a, b, minimum, range_px):
    def match(x, y):
        processor = cv2.StereoSGBM_create(
            minDisparity=minimum,
            numDisparities=range_px,
            blockSize=5,
            P1=8 * 3 * 25,
            P2=32 * 3 * 25,
            disp12MaxDiff=2,
            preFilterCap=39,
            uniquenessRatio=7,
            speckleWindowSize=42,
            speckleRange=2,
            mode=cv2.STEREO_SGBM_MODE_SGBM_3WAY,
        )
        return processor.compute(x, y).astype(np.float32) / 16.0

    return match(a, b), match(cv2.flip(b, 1), cv2.flip(a, 1))[:, ::-1]


@dataclass(frozen=True)
class Cloud:
    xyz: np.ndarray
    rgb: np.ndarray
    uv: np.ndarray
    disparity: np.ndarray
    error: np.ndarray
    baseline: float

    def within(self, outline, margin=2):
        if outline.shape != (480, 640):
            raise Blocked("Uncalibrated selection")
        mask = (
            cv2.dilate(
                outline.astype(np.uint8),
                np.ones((2 * margin + 1, 2 * margin + 1), np.uint8),
            )
            > 0
        )
        u, v = np.rint(project(self.xyz)).astype(int).T
        inside = (u >= 0) & (v >= 0) & (u < 640) & (v < 480)
        i = np.flatnonzero(inside)
        inside[i] = mask[v[i], u[i]]
        return inside

    def stats(self):
        z = (self.xyz[:, 2] - TABLE) * 1000
        return dict(
            measured=len(z),
            gap_mm=1000 * self.baseline,
            consistency_px=np.percentile(self.error, [50, 90]).tolist(),
            height_mm=np.percentile(z, [10, 50, 90, 99]).tolist(),
        )


def measure(left, right, a, b, target):
    if np.array_equal(a, b):
        raise Blocked("Stale or blank stereo pair")
    pair = rectification(left, right, target)
    x, m = pair.image(a, 0)
    y, n = pair.image(b, 1)
    distance = left.eye[2] - TABLE
    if not 0.195 <= distance <= 0.43:
        raise Blocked("No usable measurement volume")
    k = FOCAL * pair.baseline
    near = max(0.146, distance - 0.142)
    dmin = max(1, math.floor(k / (distance + 0.025)) - 3)
    dmax = min(255, math.ceil(k / near) + 4)
    number = 16 * math.ceil((dmax - dmin) / 16)
    dl, dr = solve(x, y, dmin, number)
    v, u = np.nonzero(m & (dl >= dmin) & (dl < dmax))
    d = dl[v, u]
    uu = np.rint(u - d).astype(int)
    ok = (uu >= 0) & (uu < 640)
    uu = uu.clip(0, 639)
    error = np.abs(d - dr[v, uu])
    ok &= n[v, uu] & (dr[v, uu] >= dmin) & (error <= 1.25)
    idx = np.flatnonzero(ok)
    uv = np.column_stack((u[idx], v[idx]))
    xyz = pair.xyz(uv, d[idx].astype(float))
    in_range = (xyz[:, 2] >= TABLE - 0.012) & (xyz[:, 2] < TABLE + 0.142)
    if np.count_nonzero(in_range) < 500:
        raise Blocked("Insufficient stereo consistency")
    selection = idx[in_range]
    return Cloud(
        xyz[in_range],
        x[v[selection], u[selection]],
        uv[in_range],
        d[selection],
        error[selection],
        pair.baseline,
    )


def survey(before, after, side, target):
    key = "cam_" + side + "_wrist"
    left, right = (wrist(obs["state"], side) for obs in (before, after))
    return measure(
        left,
        right,
        before["vision"][key]["color"],
        after["vision"][key]["color"],
        target,
    )
