"""Public RGB-D measurements for the offscreen Panda experiment.

No access to scene XML, segment IDs, body poses, task labels or native rewards.
The simulator supplies registered optical depth, calibration and proprioception.
"""

from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import math

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from gpt_g1.g1_perception import CameraGeometry, deproject_depth_pixels


@dataclass(frozen=True)
class Frame:
    rgb: np.ndarray
    depth: np.ndarray
    K: np.ndarray
    T: np.ndarray
    step: int

    def points(self):
        """Unproject pixel centres once using the G1 optical depth convention."""
        h, w = self.depth.shape
        if self.rgb.shape != (h, w, 3) or self.rgb.dtype != np.uint8 or self.step < 0:
            raise ValueError("Inconsistent calibrated view")
        camera = CameraGeometry(
            w,
            h,
            tuple(self.K),
            (),
            tuple(self.T),
            1.0,
            "sim-agentview",
            rgb_depth_registered=True,
            distortion_model="none",
        )
        v, u = np.indices((h, w))
        pixels = np.column_stack([u.ravel(), v.ravel()]) + 0.5
        xyz = deproject_depth_pixels(pixels, self.depth.ravel(), camera)
        return (xyz @ self.T[:3, :3].T + self.T[:3, 3]).reshape(h, w, 3)

    @property
    def fingerprint(self):
        h = sha256(str(self.step).encode())
        for a in (self.rgb, self.depth, self.K, self.T):
            h.update(a.tobytes())
        return h.hexdigest()


@dataclass(frozen=True)
class Patch:
    xy: np.ndarray
    top: float
    length: float
    width: float
    yaw: float
    box: tuple[int, int, int, int]
    clipped: bool

    def public(self, ref, table):
        return dict(
            ref=ref,
            box_px=list(self.box),
            top_above_table_mm=round(1000 * (self.top - table)),
            span_mm=[round(1000 * x) for x in (self.length, self.width)],
            clipped=self.clipped,
        )


@dataclass(frozen=True)
class View:
    frame: Frame
    table: float
    patches: dict[str, Patch]

    def describe(self):
        return {
            "step": self.frame.step,
            "objects": [p.public(ref, self.table) for ref, p in self.patches.items()],
        }

    def release_image(self, wrist):
        image = Image.fromarray(np.concatenate([self.frame.rgb, wrist.rgb], axis=1))
        data = BytesIO()
        image.save(data, format="PNG")
        return data.getvalue()

    def detail(self, close):
        """Re-use current refs only for simultaneous images with matching optical geometry."""
        scale = close.rgb.shape[0] / self.frame.rgb.shape[0]
        if (
            close.step != self.frame.step
            or not np.allclose(close.T, self.frame.T)
            or scale <= 1
            or close.rgb.shape[1] != scale * self.frame.rgb.shape[1]
            or not np.allclose(close.K[:2], scale * self.frame.K[:2])
        ):
            raise ValueError("Magnified view does not share the active camera and time")
        n = max(len(self.patches), 1)
        columns = min(4, n)
        cell = 240
        result = Image.new("RGB", (columns * cell, math.ceil(n / columns) * cell), "#242627")
        draw = ImageDraw.Draw(result)
        raw = Image.fromarray(close.rgb)
        font = ImageFont.load_default(size=24)
        for i, (ref, p) in enumerate(self.patches.items()):
            left, t, r, b = (int(scale * e) for e in p.box)
            crop = raw.crop((max(left - 3, 0), max(t - 3, 0), min(r + 3, raw.width), min(b + 3, raw.height)))
            if p.length > 1.45 * p.width and p.top - self.table < p.width and crop.height > crop.width:
                crop = crop.transpose(Image.Transpose.ROTATE_270)
            ratio = min((cell - 12) / crop.width, (cell - 42) / crop.height)
            crop = crop.resize(
                (round(crop.width * ratio), round(crop.height * ratio)), Image.Resampling.LANCZOS
            )
            x = (i % columns) * cell
            y = (i // columns) * cell
            result.paste(crop, (x + (cell - crop.width) // 2, y + 36 + (cell - 42 - crop.height) // 2))
            draw.text((x + cell // 2, y + 18), ref, anchor="mm", fill="#ffed65", font=font)
        data = BytesIO()
        result.save(data, format="PNG")
        return data.getvalue()

    def labelled(self):
        """Mark the measured regions without replacing the texture with a class label."""
        image = Image.fromarray(self.frame.rgb).resize(
            (self.frame.rgb.shape[1] * 2, self.frame.rgb.shape[0] * 2)
        )
        draw = ImageDraw.Draw(image)
        font = ImageFont.load_default(size=23)
        for ref, patch in self.patches.items():
            left, t, r, b = (n * 2 for n in patch.box)
            x = max(19, min((left + r) // 2, image.width - 20))
            y = max(16, t - 15)
            draw.rectangle((left, t, r - 1, b - 1), outline="#fff977", width=2)
            draw.rounded_rectangle((x - 18, y - 14, x + 18, y + 14), 4, fill="#ffed65", outline="#18181a")
            draw.text((x, y), ref, font=font, anchor="mm", fill="#151515")
        data = BytesIO()
        image.save(data, format="PNG")
        return data.getvalue()


def support(xyz):
    """Dominant horizontal support in the reachable workspace, in world metres."""
    near = np.abs(xyz[..., :2]).max(axis=2) < 0.49
    height = xyz[..., 2][near]
    if len(height) < 100:
        raise ValueError("Insufficient visible workspace")
    values, counts = np.unique(np.rint(height * 500), return_counts=True)
    peak = values[counts.argmax()] / 500
    inliers = height[np.abs(height - peak) < 0.002]
    if len(inliers) < 0.12 * len(height):
        raise ValueError("Uncertain table height")
    return float(np.median(inliers))


def footprint(points):
    # Estimate the closing axis at the exposed top, so a bottle's neck is not
    # enlarged by its body and an oblique view does not shift the grasp centre.
    top = float(np.percentile(points[:, 2], 99))
    cap = points[points[:, 2] >= top - 0.006]
    # A peaked package may expose only a narrow ridge. Use its visible body
    # at grasp height instead of treating this ridge as the object width.
    if len(cap) >= 20 and min(cv2.minAreaRect(cap[:, :2].astype(np.float32))[1]) < 0.012:
        cap = points[points[:, 2] >= top - 0.050]
    if len(cap) < 20:
        return None
    center, sides, degrees = cv2.minAreaRect(cap[:, :2].astype(np.float32))
    width, length = sorted(sides)
    if not (0.009 < width <= length < 0.35):
        return None
    yaw = math.radians(degrees) + (math.pi / 2 if sides[0] < sides[1] else 0)
    yaw = (yaw + math.pi / 2) % math.pi - math.pi / 2
    if length < 1.12 * width:
        yaw = 0.0
    return np.asarray(center), top, length, width, yaw


def measure(frame, number):
    xyz = frame.points()
    table = support(xyz)
    z = xyz[..., 2]
    mask = (z > table + 0.009) & (z < table + 0.24) & (np.abs(xyz[..., :2]).max(axis=2) < 0.42)
    # Occlusion can join distant objects in the image. Resolve connectivity
    # on the support plane with a 2 mm grid and one pixel of gap closing.
    v, u = np.where(mask)
    sample = xyz[v, u]
    i, j = np.rint(sample[:, :2].T * 500).astype(int) + 212
    grid = np.zeros((425, 425), np.uint8)
    grid[i, j] = 1
    count, labels = cv2.connectedComponents(cv2.dilate(grid, np.ones((3, 3), np.uint8)))
    groups = labels[i, j]
    found = []
    for idx in range(1, count):
        take = groups == idx
        if take.sum() < 100:
            continue
        left, t, w, h = cv2.boundingRect(np.stack([u[take], v[take]], axis=1).astype(np.int32))
        if min(w, h) < 6:
            continue
        points = sample[take]
        if np.percentile(points[:, 2], 5) > table + 0.09:
            continue
        geometry = footprint(points)
        if geometry is None:
            continue
        box = left, t, left + w, t + h
        clipped = not (left and t and left + w < z.shape[1] and t + h < z.shape[0])
        found.append(Patch(*geometry, box, clipped))
    found.sort(key=lambda p: (p.box[0] + p.box[2], p.box[1]))
    if len(found) > 26:
        raise ValueError("More than 26 candidate surfaces")
    return View(frame, table, {f"{chr(65 + i)}{number}": p for i, p in enumerate(found)})


def deposition_evidence(before, after, source, destination, wrist_before, wrist_after):
    """Test removal and arrival separately without reading the benchmark predicate.

    Compare the same world-registered 4 mm cells in both wrist views. Exclude
    the gripper close to the camera and a band around the receiver boundary.
    """
    if not (before.frame.step < wrist_before.step < wrist_after.step <= after.frame.step):
        raise ValueError("Invalid measurement order")
    if abs(before.table - after.table) > 0.005:
        return {"supported": False, "reason": "Changed support plane"}

    def surface(frame):
        cloud = frame.points()
        xy = cloud[:, :, :2] - destination.xy
        z = cloud[:, :, 2] - before.table
        radius = min(0.11, 0.37 * destination.width)
        mask = (
            (np.linalg.norm(xy, axis=2) < radius)
            & (frame.depth > 0.12)
            & (z > -0.008)
            & (z < destination.top - before.table + 0.08)
        )
        u, v = (np.rint(xy[mask] / 0.004) + 30).astype(int).T
        grid = np.full((61, 61), -np.inf)
        np.maximum.at(grid, (u, v), z[mask])
        return grid

    old, new = surface(wrist_before), surface(wrist_after)
    valid = np.isfinite(old) & np.isfinite(new)
    gain = new[valid] - old[valid]
    raised = int((gain > 0.012).sum())
    cloud = after.frame.points()
    # Sample the measured oriented footprint, including its long axis. An
    # inscribed circle can miss most of the visible support on oblique views.
    c, s = math.cos(source.yaw), math.sin(source.yaw)
    local = (cloud[:, :, :2] - source.xy) @ np.array([[c, -s], [s, c]])
    core = np.all(np.abs(local) < 0.46 * np.array([source.length, source.width]), axis=2)
    height = cloud[core][:, 2] - before.table
    visible = int((np.abs(height) < 0.006).sum())
    cleared = visible >= 20 and visible > 0.7 * len(height)
    return {
        "source_cleared": bool(cleared),
        "visible_support_pixels": visible,
        "source_footprint_pixels": len(height),
        "matched_wrist_cells": len(gain),
        "raised_cells": raised,
        "cell_mm": 4,
        "threshold_mm": 12,
        "supported": bool(cleared and len(gain) >= 40 and raised >= 14),
    }
