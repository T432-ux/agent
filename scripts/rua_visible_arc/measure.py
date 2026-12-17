"""Offline hypothesis: remeasure a missing support from separated arcs in the live RGB."""

from math import dist

import cv2
import numpy as np

from rua_dojo.arm import Blocked
from rua_layout import board


def matches(now, old):
    return (
        dist(now.xy, old.xy) < 0.008
        and abs(now.diameter - old.diameter) < 0.012
        and board.difference(now.rim, old.rim) < 72
    )


def rim(rgb, old):
    """Use the previous ellipse only to locate the search region, never as a result."""
    if rgb.shape != (480, 640, 3) or rgb.dtype != np.uint8:
        raise Blocked("Calibrated view required")
    _, _, w, h = old.box
    u, v = old.centre
    if not (w < u < 640 - w and h < v < 480 - h):
        raise Blocked("Support search crosses the frame boundary")
    # Find the strongest outward transition near the rim along each ray.
    # Reject centre spill, shadows on the exterior, and insufficient angular coverage.
    angles = np.arange(96) * (2 * np.pi / 96)
    rays = np.stack([np.cos(angles) * (w / 2), np.sin(angles) * (h / 2)], axis=1)
    radius = np.arange(0.70, 1.301, 0.025)
    coords = np.asarray(old.centre) + rays[:, None, :] * radius[None, :, None]
    colors = cv2.remap(rgb, coords.astype(np.float32), None, cv2.INTER_LINEAR).astype(
        float
    )
    transitions = np.linalg.norm(colors[:, 4:] - colors[:, :-4], axis=2)
    candidates = radius[2:-2]
    transitions[:, (candidates < 0.85) | (candidates > 1.15)] = 0
    k = transitions.argmax(axis=1)
    i = np.arange(len(k))
    inside = np.linalg.norm(colors[i, k] - old.rim, axis=1)
    outside = np.linalg.norm(colors[i, k + 4] - old.rim, axis=1)
    good = (transitions[i, k] >= 50) & (inside < 55) & (outside > 75)
    sectors = np.sum(good.reshape(16, 6), axis=1) >= 3
    if (
        good.sum() < 60
        or sectors.sum() < 12
        or not all(q.sum() >= 2 for q in sectors.reshape(4, 4))
    ):
        raise Blocked("Insufficient separated rim evidence")
    points = coords[i, k + 2][good]
    measured = board.disk(rgb, points.astype(np.float32).reshape(-1, 1, 2))
    if not measured or not matches(measured, old):
        raise Blocked("Rim does not reidentify the same support")
    return measured, int(good.sum()), int(sectors.sum())


def verify(rgb, reference, expected):
    """Only a single absent contour is eligible. Preserve pose and appearance limits."""
    observed = board.circles(rgb)
    aligned, recovered = [], []
    for j, old in enumerate(reference.pads):
        nearby = [p for p in observed if dist(p.xy, old.xy) < old.diameter * 0.4]
        if len(nearby) == 1 and matches(nearby[0], old):
            aligned.append(nearby[0])
        elif nearby or recovered:
            raise Blocked("Ambiguous, moved, or multiple missing supports")
        else:
            disk, rays, sectors = rim(rgb, old)
            aligned.append(disk)
            recovered.append(dict(index=j, rays=rays, sectors=sectors))
    if not recovered:
        return board.verify(rgb, reference, expected), []
    placed = board.measurement(rgb, aligned)
    if set(placed) != set(expected) or len(set(expected)) != len(reference.pieces):
        raise Blocked("Measured occupancy disagrees with transfer")
    pieces = []
    for target, idx in zip(reference.pieces, expected, strict=True):
        piece = placed[idx]
        pad = reference.pads[idx]
        if (
            abs(piece.width - target.width) > 0.007
            or not board.agrees(piece, target)
            or dist(piece.xy, pad.xy) > 0.17 * pad.diameter
        ):
            raise Blocked("Piece pose or appearance disagrees with assignment")
        pieces.append(piece)
    return tuple(pieces), recovered
