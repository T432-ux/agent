"""Track a near-horizontal solid edge relative to a gripper, independent of hue."""

from dataclasses import dataclass
import cv2
import numpy as np

from rua_dojo.arm import Blocked, PAD, sensors
from rua_inhand.witness import aperture
from rua_parallax.optics import wrist


@dataclass(frozen=True)
class Line:
    top: float
    slope: float
    fraction: float
    scale: float


def detect(rgb, uv, scale):
    if rgb.shape != (480, 640, 3) or rgb.dtype != np.uint8 or not np.isfinite(scale):
        raise Blocked("Uncalibrated silhouette")
    x, y = map(round, uv)
    w = round(0.29 * scale)
    top = round(y - 0.92 * scale)
    bottom = round(y - 0.32 * scale)
    if w < 12 or x - w < 0 or x + w >= 640 or top < 3 or bottom + 3 >= 480:
        return None
    tile = rgb[top - 2 : bottom + 2, x - w : x + w + 1].astype(np.int16)
    contrast = np.abs(tile[4:] - tile[:-4]).max(2)
    peak = np.maximum(tile[4:], tile[:-4]).max(2)
    gradient = contrast.astype(np.float32) / np.maximum(80, peak)
    indices = np.argmax(gradient, axis=0)
    good = gradient.max(0) >= 0.18
    u = np.arange(-w, w + 1)
    if good.mean() < 0.70:
        return None
    # Robust line fit rejects most texture edges and narrow highlights.
    points = np.column_stack([u[good], indices[good]]).astype(np.float32)
    ux, uy, px, py = cv2.fitLine(points, cv2.DIST_HUBER, 0, 0.01, 0.01).ravel()
    if abs(ux) < 0.8:
        return None
    support = good & (abs(indices - (py + (u - px) * uy / ux)) < 2.6)
    if support.mean() < 0.67 or np.ptp(u[support]) < 1.4 * w:
        return None
    slope, c = np.polyfit(u[support], indices[support] + top, 1)
    return Line(
        round(float(c), 4),
        round(float(slope), 6),
        round(float(support.mean()), 5),
        round(float(scale), 4),
    )


def read(obs, leg):
    side = leg.arm.side
    state = obs["state"]
    _, p, r = sensors(state, side)
    centre = p + PAD * r[:, 0]
    camera = wrist(state, side)
    scale = (
        leg.source.width
        * camera.focal
        / float((centre - camera.eye) @ camera.basis[:, 2])
    )
    rgb = obs["vision"]["cam_" + side + "_wrist"]["color"]
    line = detect(rgb, camera.project(centre), scale)
    return line, round(aperture(state, side) - leg.clamp, 6)


def risk(line, error, previous=None):
    if not np.isfinite(error) or error > 0.15:
        return "aperture"
    if line is None:
        return "missing"
    if abs(line.slope) > 0.07:
        return "angle"
    if previous is not None and abs(line.top - previous.top) / line.scale > 0.09:
        return "shift"
    return "steady"
