"""Find empty compartments in a wrist view, in the measured front-camera reference frame."""

from dataclasses import asdict, dataclass
import math

import cv2
import numpy as np

from servo import Refusal


@dataclass(frozen=True)
class Extent:
    center: tuple
    extent: tuple
    table: float
    top: float
    step: int


@dataclass(frozen=True)
class Pocket:
    center: tuple
    length: float
    width: float
    yaw: float
    wall: float
    floor: float
    step: int

    def dump(self):
        return asdict(self)


def bounds(view, target):
    """Use the full visible body. The highest edge may be just one section."""
    x0, y0, x1, y1 = target.box
    a = view.frame.points()[y0:y1, x0:x1].reshape(-1, 3)
    p = a[
        (a[:, 2] > view.table + 0.012)
        & (a[:, 2] < target.top + 0.01)
        & (np.max(np.abs(a[:, :2]), axis=1) < 0.5)
    ]
    if len(p) < 150:
        raise Refusal("Not enough visible support")
    b = np.percentile(p[:, :2], [0.5, 99.5], axis=0)
    span = b[1] - b[0]
    if min(span) < 0.075 or max(span) > 0.52 or np.any(np.abs(b.mean(0)) > 0.415):
        raise Refusal("Insufficient coverage of the receiver")
    return Extent(
        tuple(b.mean(0)), tuple(span), view.table, target.top, view.frame.step
    )


def segments(xyz, observed, tick):
    """Measure a wall mask and enclosed horizontal free regions at 2 mm pitch."""
    if tick <= observed.step:
        raise Refusal("The wrist view must follow inspection")
    center = np.asarray(observed.center)
    limit = np.asarray(observed.extent) / 2 + 0.014
    cloud = xyz.reshape(-1, 3)
    region = cloud[
        (np.abs(cloud[:, :2] - center) < limit).all(1)
        & (cloud[:, 2] > observed.table - 0.008)
        & (cloud[:, 2] < observed.top + 0.012)
    ]
    step = 0.002
    origin = 151
    if len(region) < 500:
        raise Refusal("Insufficient wrist coverage")
    ij = np.rint((region[:, :2] - center) / step).astype(int) + origin
    if np.any(ij < 0) or np.any(ij > 2 * origin):
        raise Refusal("Receiver too large for inspection")
    height = np.zeros((2 * origin + 1, 2 * origin + 1), np.float32)
    np.maximum.at(height, tuple(ij.T), region[:, 2] - observed.table)
    mask = (height > max(0.035, 0.22 * (observed.top - observed.table))).astype(
        np.uint8
    )
    closed = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    walls = cv2.dilate(closed, np.ones((3, 3), np.uint8))
    count, labels, rects, _ = cv2.connectedComponentsWithStats(
        1 - walls, connectivity=4
    )
    holes = []
    for k in range(1, count):
        v, u, w, h, n = rects[k]
        if (
            n < 260
            or v == 0
            or u == 0
            or v + w >= walls.shape[1]
            or u + h >= walls.shape[0]
        ):
            continue
        hole = (labels == k).astype(np.uint8)
        ids = np.column_stack(np.where(hole > 0)).astype(np.float32)
        xy, wh, angle = cv2.minAreaRect(ids)
        width, length = sorted(q * step for q in wh)
        if width < 0.032 or length > 0.27 or n * step**2 < 0.74 * width * length:
            continue
        yaw = math.radians(angle) + (math.pi / 2 if wh[0] < wh[1] else 0.0)
        yaw = (yaw + math.pi / 2) % math.pi - math.pi / 2
        edge = cv2.dilate(hole, np.ones((11, 11), np.uint8))
        heights = height[(edge > 0) & (mask > 0)]
        floor = height[(hole > 0) & (height > 0.001)]
        if len(heights) < 45 or len(floor) < n * 0.12:
            continue
        low = float(np.median(floor))
        high = float(np.percentile(heights, 98))
        if high - low < 0.028:
            continue
        origin_xy = center + (np.asarray(xy) - origin) * step
        holes.append(
            Pocket(
                tuple(origin_xy),
                length,
                width,
                yaw,
                observed.table + high,
                observed.table + low,
                tick,
            )
        )
    # Assign handles by measured area, independent of language or scoring.
    if not 2 <= len(holes) <= 10:
        raise Refusal("No unambiguous set of compartments")
    holes.sort(key=lambda p: (-round(p.width * p.length, 5), p.center[0], p.center[1]))
    return {chr(65 + i): p for i, p in enumerate(holes)}


def slots(frame, observed):
    return segments(frame.points(), observed, frame.step)


def orientation(source, destination):
    """Choose a fitting axis with the shortest wrist rotation, modulo pi."""
    a, b = source.length, source.width
    options = []
    for k in (0, 1):
        t = destination.yaw + k * math.pi / 2
        if k:
            a, b = b, a
        if a + 0.004 > destination.length or b + 0.004 > destination.width:
            continue
        diff = (t - source.yaw + math.pi / 2) % math.pi - math.pi / 2
        options.append((abs(diff), source.yaw + diff))
    if not options:
        raise Refusal("Object cannot pass through the measured aperture")
    return min(options)[1]


def height_change(old, new, pocket, floor):
    """Require new, persistent height inside this specific aperture."""
    if old.step != pocket.step or new.step <= old.step:
        raise Refusal("Expired compartment measurement")
    c, s = math.cos(pocket.yaw), math.sin(pocket.yaw)
    axes = np.array([[c, -s], [s, c]])

    def field(frame):
        points = frame.points().reshape(-1, 3)
        xy = (points[:, :2] - pocket.center) @ axes
        ok = (np.abs(xy) < np.array([pocket.length, pocket.width]) * 0.5 - 0.003).all(1)
        ok &= (points[:, 2] > floor - 0.006) & (points[:, 2] < pocket.wall + 0.19)
        samples = np.rint(xy[ok] / 0.004).astype(int) + 48
        h = np.zeros((97, 97))
        np.maximum.at(h, tuple(samples.T), points[ok, 2])
        return h

    before, after = field(old), field(new)
    matched = (before > 0) & (after > 0)
    raised = matched & (after - before > 0.02)
    return dict(
        common=int(matched.sum()),
        raised=int(raised.sum()),
        present=bool(matched.sum() >= 50 and raised.sum() >= 28),
    )
