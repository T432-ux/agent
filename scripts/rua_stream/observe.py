"""Frame-local RGB-D references. No access to the simulator, script or object list."""

from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import math

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from gpt_g1.g1_perception import CameraGeometry, deproject_depth_pixels


@dataclass(frozen=True)
class Region:
    xy: tuple
    z: float
    width: float
    length: float
    yaw: float
    hue: float
    box: tuple
    kind: str

    def same(self, other):
        diff = abs(self.hue - other.hue)
        return self.kind == other.kind and min(diff, 180 - diff) < 6

    def record(self):
        return {
            "xy_mm": [round(c * 1000, 2) for c in self.xy],
            "top_mm": round(self.z * 1000, 2),
            "span_mm": [round(self.width * 1000, 2), round(self.length * 1000, 2)],
            "yaw_rad": round(self.yaw, 4),
            "hue": self.hue,
            "box": self.box,
            "kind": self.kind,
        }


@dataclass(frozen=True)
class Shot:
    tick: int
    captured: int
    rgb: np.ndarray
    regions: dict[str, Region]
    fingerprint: str

    def match(self, original):
        found = [r for r in self.regions.values() if original.same(r)]
        return found[0] if len(found) == 1 else None

    def changes(self, previous):
        """Motion belongs to an unambiguous visual correspondence, never to a letter."""
        changes = {}
        for ref, current in self.regions.items():
            if current.kind != "piece":
                continue
            before = previous.match(current)
            if before and self.match(before) is current:
                changes[ref] = [
                    round(1000 * (a - b)) for a, b in zip(current.xy, before.xy)
                ]
        return changes

    def labelled(self):
        image = Image.fromarray(self.rgb)
        draw = ImageDraw.Draw(image)
        font = ImageFont.load_default(size=21)
        for ref, region in self.regions.items():
            left, top, width, _ = region.box
            x, y = left + width // 2, max(14, top - 17)
            draw.rounded_rectangle(
                (x - 14, y - 13, x + 14, y + 12),
                5,
                fill="#111621",
                outline="#ffffff",
                width=1,
            )
            draw.text((x, y), ref, anchor="mm", fill="white", font=font)
        buf = BytesIO()
        image.save(buf, format="PNG", compress_level=2)
        return buf.getvalue()


def measure(tick, captured, image):
    """Measure exposed, chromatic surfaces above a mostly horizontal, neutral table."""
    rgb, depth, intrinsic, pose = image
    height, width = depth.shape
    if (
        rgb.shape != (height, width, 3)
        or rgb.dtype != np.uint8
        or not np.isfinite(depth).all()
    ):
        raise ValueError("Incomplete RGB-D exposure")
    if not np.allclose(pose[:3, 2], [0, 0, -1], atol=1e-5):
        raise ValueError("The table detector needs a calibrated overhead view")
    camera = CameraGeometry(
        width,
        height,
        tuple(intrinsic),
        (),
        tuple(pose),
        1.0,
        "overhead",
        rgb_depth_registered=True,
        distortion_model="none",
    )
    table = float(np.median(depth))
    if abs(table - pose[2, 3]) > 0.002:
        raise ValueError("Table and robot frame disagree")
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    colored = (hsv[:, :, 1] > 105) & (hsv[:, :, 2] > 55)
    z = table - depth
    parts = []
    for kind, low, high in (("piece", 0.016, 0.09), ("tray", 0.002, 0.012)):
        visible = (colored & (z > low) & (z < high)).astype(np.uint8)
        count, labels, stats, _ = cv2.connectedComponentsWithStats(visible)
        for i in range(1, count):
            left, top, w, h, n = map(int, stats[i])
            if (
                n < 140
                or min(w, h) < 10
                or left == 0
                or top == 0
                or left + w == width
                or top + h == height
            ):
                continue
            roi = labels[top : top + h, left : left + w]
            y, x = np.where(roi == i)
            y, x = y + top, x + left
            peak = float(np.percentile(z[y, x], 90))
            use = z[y, x] > peak - 0.002
            y, x = y[use], x[use]
            if len(x) < 100:
                continue
            px = np.column_stack((x, y)) + 0.5
            pts = deproject_depth_pixels(px, depth[y, x], camera)
            points = (pts @ pose[:3, :3].T + pose[:3, 3])[:, :2].astype(np.float32)
            center, sides, angle = cv2.minAreaRect(points)
            a, b = sorted(sides)
            if not (0.012 < a <= b < 0.245):
                continue
            if kind == "tray" and a < 0.075:
                continue
            if kind == "piece" and b > 0.095:
                continue
            yaw = math.radians(angle) + (math.pi / 2 if sides[0] > sides[1] else 0)
            yaw = (yaw + math.pi / 2) % math.pi - math.pi / 2
            if b < 1.15 * a:
                yaw = 0.0
            hue = float(np.median(hsv[y, x, 0]))
            parts.append(
                Region(tuple(center), peak, a, b, yaw, hue, (left, top, w, h), kind)
            )
    # Letters refer to this frame alone. Order by observed position, never asset identity.
    parts.sort(key=lambda r: (round(r.xy[0], 3), -r.xy[1]))
    if len(parts) > 8:
        raise ValueError("Too many patches for this interface")
    digest = sha256()
    for data in (rgb, depth, intrinsic, pose):
        digest.update(data.tobytes())
    return Shot(
        tick,
        captured,
        rgb,
        {chr(65 + i): p for i, p in enumerate(parts)},
        digest.hexdigest(),
    )


def reached(before, after, source, dest):
    """Can the public images support a deposit at the requested receiver?"""
    part = before.regions[source]
    tray = before.regions[dest] if isinstance(dest, str) else dest
    now = after.match(part)
    if now is None:
        return False
    return (
        math.dist(now.xy, part.xy) > 0.045
        and math.dist(now.xy, tray.xy) < 0.037
        and abs(now.z - part.z) < 0.011
        and abs(now.width - part.width) < 0.009
        and abs(now.length - part.length) < 0.009
    )


def wrist_check(item, image):
    """Independently re-observe a selected top surface before closing in on it."""
    rgb, depth, intrinsic, pose = image
    height, width = depth.shape
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    dh = np.abs(hsv[:, :, 0].astype(float) - item.hue)
    valid = (np.minimum(dh, 180 - dh) < 6) & (hsv[:, :, 1] > 105) & (hsv[:, :, 2] > 55)
    y, x = np.where(valid & np.isfinite(depth) & (depth > 0.04))
    camera = CameraGeometry(
        width,
        height,
        tuple(intrinsic),
        (),
        tuple(pose),
        1.0,
        "wrist",
        rgb_depth_registered=True,
        distortion_model="none",
    )
    matched = 0
    if len(x) > 0:
        pts = deproject_depth_pixels(np.column_stack([x, y]) + 0.5, depth[y, x], camera)
        xyz = pts @ pose[:3, :3].T + pose[:3, 3]
        core = np.linalg.norm(xyz[:, :2] - item.xy, axis=1) < 0.27 * item.width
        matched = int((core & (np.abs(xyz[:, 2] - item.z) < 0.004)).sum())
    return {"matched": matched, "confirmed": matched >= 45}
