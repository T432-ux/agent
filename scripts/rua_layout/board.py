"""Read visible circular supports, loose square solids, and separate controls."""

from dataclasses import asdict, dataclass
from math import dist

import cv2
import numpy as np

from rua_dojo.arm import Blocked, TABLE
from rua_dojo.vision import surface
from rua_surface.outline import image_fields, align, rate, patch
from rua_surface.tracking import agrees
from rua_tap.faces import Cap

PLANE = TABLE + 0.002


@dataclass(frozen=True)
class Disk:
    box: tuple
    centre: tuple
    xy: tuple
    diameter: float
    rim: tuple
    centre_colour: tuple
    spread: float
    error: float

    def dump(self):
        return asdict(self)


@dataclass(frozen=True)
class Board:
    pads: tuple
    pieces: tuple
    state: tuple
    switches: dict

    def centres(self):
        return tuple(p.xy for p in self.pads)

    def dump(self):
        return dict(
            pads=[p.dump() for p in self.pads],
            pieces=[p.dump() for p in self.pieces],
            state=self.state,
            switches={k: v.dump() for k, v in self.switches.items()},
        )


def difference(a, b):
    return np.linalg.norm(np.array(a, dtype=float) - b)


def disk(rgb, c):
    area = cv2.contourArea(c)
    box = cv2.boundingRect(c)
    x, y, w, h = box
    if (
        min(w, h) < 15
        or max(w, h) > 92
        or not 0.67 < area / (w * h) < 0.86
        or len(c) < 24
        or not 0.6 < h / w < 1.22
    ):
        return None
    centre, axes, angle = cv2.fitEllipse(c)
    if min(axes) < 12 or max(axes) > min(axes) * 1.55:
        return None
    theta = np.radians(angle)
    transform = (
        np.array([[np.cos(theta), -np.sin(theta)], [np.sin(theta), np.cos(theta)]])
        * 2
        / axes
    )
    r = np.linalg.norm((c[:, 0] - centre) @ transform, axis=1)
    error = float(np.sqrt(np.mean((r - 1) ** 2)))
    if error > 0.064:
        return None
    u, v = centre
    xy = surface([u + 0.5, v + 0.5], PLANE)
    if abs(xy[0]) > 0.48 or not -0.366 < xy[1] < 0.3:
        return None
    width = dist(surface([u - w / 2, v], PLANE), surface([u + w / 2, v], PLANE))
    height = dist(surface([u, v - h / 2], PLANE), surface([u, v + h / 2], PLANE))
    if not 0.78 < height / width < 1.22 or not 0.035 < width < 0.142:
        return None
    crop = rgb[y : y + h, x : x + w]
    vv, uu = np.indices(crop.shape[:2])
    r = np.linalg.norm(
        (np.stack((uu + x, vv + y), axis=2) - centre) @ transform, axis=-1
    )
    rim = crop[(r > 0.78) & (r < 0.915)]
    inner = crop[r < 0.60]
    if len(rim) < 28 or len(inner) < 40:
        return None
    edge = np.median(rim, axis=0)
    tone = np.median(inner, axis=0)
    spread = np.linalg.norm(inner.astype(float) - edge, axis=1)
    return Disk(
        box,
        tuple(centre),
        tuple(xy),
        0.5 * (width + height),
        tuple(int(z) for z in edge),
        tuple(int(z) for z in tone),
        float(np.median(spread)),
        error,
    )


def circles(rgb):
    if rgb.shape != (480, 640, 3) or rgb.dtype != np.uint8:
        raise Blocked("Calibrated view required")
    smooth = cv2.GaussianBlur(rgb, (3, 3), 0.75)
    choices = []
    for low in (28, 46, 65, 88):
        edges = cv2.Canny(smooth, low, round(2.3 * low))
        contour = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
        for c in cv2.findContours(contour, cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)[0]:
            item = disk(rgb, c)
            if item:
                choices.append(item)
    out = []
    for item in sorted(choices, key=lambda x: x.error - 0.75 * x.diameter):
        if all(
            dist(p.xy, item.xy) > 0.52 * max(p.diameter, item.diameter) for p in out
        ):
            out.append(item)
    return sorted(out, key=lambda p: p.xy)


def solids(rgb, pads):
    field, _ = image_fields(rgb)
    proposals = np.array(
        [
            [*p.xy, factor * p.diameter, yaw]
            for p in pads
            for factor in np.linspace(0.3, 0.68, 5)
            for yaw in np.linspace(-np.pi / 4, np.pi / 4, 10, endpoint=False)
        ]
    )
    for span in (4, 4, 3, 3, 2, 2, 1):
        align(field, proposals, PLANE, span)
    quality, share = rate(field, proposals, PLANE)
    results = []
    for j in np.argsort(-quality - 0.4 * share):
        pose = proposals[j]
        if not (0.021 <= pose[2] <= 0.074 and quality[j] > 0.82 and share[j] > 0.85):
            continue
        if any(dist(v.xy, pose[:2]) < 0.017 for v in results):
            continue
        results.append(patch(rgb, pose, PLANE, quality[j]))
    return results


def measurement(rgb, pads, *, initial=False):
    observed = solids(rgb, pads)
    placed = {}
    for i, p in enumerate(pads):
        candidates = [
            x
            for x in observed
            if dist(x.xy, p.xy) < 0.30 * p.diameter
            and 0.24 * p.diameter < x.width < 0.75 * p.diameter
        ]
        if len(candidates) > 1:
            raise Blocked("Unclear object assignment on a pad")
        if candidates:
            piece = candidates[0]
            if difference(piece.color, p.rim) < 39:
                raise Blocked("Uncertain contrast at occupied site")
            placed[i] = piece
        elif p.spread > 39:
            raise Blocked("A pad cannot be certified empty")
    if initial and not 0 < len(placed) < len(pads):
        raise Blocked("Need movable pieces and a vacancy")
    return placed


def group(items):
    sizes = []
    for disk in items:
        family = tuple(
            j
            for j, p in enumerate(items)
            if 0.82 < p.diameter / disk.diameter < 1.20
            and difference(p.rim, disk.rim) < 66
        )
        if len(family) >= 2:
            sizes.append(family)
    if not sizes:
        raise Blocked("No repeated support surfaces")
    winning = max(sizes, key=len)
    if not 2 <= len(winning) <= 6 or any(
        len(x) == len(winning) and x != winning for x in sizes
    ):
        raise Blocked("Competing pad groups")
    pads = tuple(items[i] for i in winning)
    for i, p in enumerate(pads):
        if any(dist(p.xy, q.xy) < 0.51 * (p.diameter + q.diameter) for q in pads[:i]):
            raise Blocked("Overlapping supports")
    return pads


def switch(item):
    hsv = cv2.cvtColor(np.uint8([[item.centre_colour]]), cv2.COLOR_RGB2HSV)[0, 0]
    if hsv[1] < 115 or item.spread > 68 or item.diameter > 0.105:
        return None
    centre = np.array(item.centre) + 0.5
    xy = surface(centre, TABLE + 0.026)
    _, _, w, h = item.box
    return Cap(
        item.box,
        item.centre,
        tuple(xy),
        float(hsv[0]),
        item.diameter,
        round(w * h * 0.76),
        item.error,
    )


def perceive(rgb):
    items = circles(rgb)
    pads = group(items)
    placed = measurement(rgb, pads, initial=True)
    caps = [s for p in items if p not in pads and (s := switch(p)) is not None]
    if len(caps) > 4:
        raise Blocked("Too many possible confirmations")
    return Board(
        pads,
        tuple(placed.values()),
        tuple(placed),
        {chr(74 + i): v for i, v in enumerate(caps)},
    )


def verify(rgb, reference, state):
    # Reconstruct the occupancy from scratch. A matching colour alone
    # cannot confirm a placement when two objects look identical.
    items = circles(rgb)
    aligned = []
    for p in reference.pads:
        near = [
            v
            for v in items
            if dist(v.xy, p.xy) < 0.008
            and abs(p.diameter - v.diameter) < 0.012
            and difference(v.rim, p.rim) < 72
        ]
        if len(near) != 1:
            raise Blocked("Cannot reidentify a physical pad")
        aligned.append(near[0])
    placed = measurement(rgb, aligned)
    if set(placed) != set(state):
        raise Blocked("Measured occupancy disagrees with transfer")
    found = []
    for target, idx in zip(reference.pieces, state, strict=True):
        piece = placed[idx]
        if (
            abs(piece.width - target.width) > 0.007
            or not agrees(piece, target)
            or dist(piece.xy, reference.pads[idx].xy)
            > 0.17 * reference.pads[idx].diameter
        ):
            raise Blocked("Piece pose or appearance disagrees with assignment")
        found.append(piece)
    return tuple(found)


def button(rgb, cap):
    similar = [
        v
        for disk in circles(rgb)
        if (v := switch(disk)) is not None
        and dist(v.xy, cap.xy) < 0.010
        and abs(v.diameter - cap.diameter) < 0.013
        and abs((v.hue - cap.hue + 90) % 180 - 90) < 10
    ]
    if len(similar) != 1:
        raise Blocked("No unique confirmation control in current image")
    return similar[0]
