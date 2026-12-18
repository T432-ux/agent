"""Estimate two opposing boundaries jointly instead of following a single peak."""

from dataclasses import dataclass

import cv2
import numpy as np
from rua_dojo.arm import Blocked, PAD, sensors
from rua_parallax.optics import wrist


@dataclass(frozen=True)
class Boundary:
    y: float
    slope: float
    coverage: float
    strength: float


def lines(rgb, x, y, scale, sign):
    # For each slope accumulate the actual edge locations across all columns.
    # Use finite support on either side of the line and penalize isolated texture.
    half = round(0.283 * scale)
    lo, hi = (0.42, 0.85) if sign < 0 else (0.47, 0.95)
    a, b = sorted((round(y + sign * scale * lo), round(y + sign * scale * hi)))
    pad = round(0.36 * half) + 5
    i, j = max(a - pad, 0), min(b + pad + 1, 480)
    if half < 10 or j - i < 18 or x - half < 3 or x + half + 3 >= 640:
        return []
    tile = cv2.GaussianBlur(
        rgb[i:j, x - half - 2 : x + half + 3].astype(np.float32), (5, 3), 0.9
    )
    tile = tile[:, 2:-2]

    def contrast(delta):
        above, below = tile[: -2 * delta], tile[2 * delta :]
        score = np.max(abs(below - above), axis=2) / np.maximum(
            84, np.maximum(below, above).max(2)
        )
        score = np.maximum(score, np.ptp(below - above, axis=2) / 155)
        return np.pad(score, ((delta, delta), (0, 0)))

    sharp = contrast(1)
    wide = contrast(4)
    score = (
        np.minimum(sharp, 0.5 * wide) * 0.45
        + np.minimum(sharp * 0.5 + 0.25 * wide, 0.30) * 0.55
    )
    score[:4] = score[-4:] = 0
    u = np.arange(-half, half + 1, dtype=float)
    theta = np.arange(-0.36, 0.361, 0.012)
    rows = np.arange(a, b + 1)
    pos = np.rint(rows[:, None, None] + theta[None, :, None] * u - i).astype(int)
    values = score[pos.clip(0, j - i - 1), np.arange(len(u))]
    strong = values > 0.045
    ranks = np.minimum(values, 0.23).mean(2) * strong.mean(2)
    results = []
    # Non-maximum suppression keeps distinct parallel surface candidates.
    for _ in range(6):
        h, k = np.unravel_index(ranks.argmax(), ranks.shape)
        if ranks[h, k] < 0.043:
            break
        initial = rows[h]
        peak = pos[h, k]
        points = np.arange(-2, 3)[:, None] + peak
        local = score[points.clip(0, j - i - 1), np.arange(len(u))]
        offset = local.argmax(0) - 2
        good = local.max(0) > 0.064
        observed = i + peak + offset
        ranks[abs(rows - initial) < 0.064 * scale] = 0
        if good.mean() < 0.70 or np.ptp(u[good]) < 1.64 * half:
            continue
        fit = np.polyfit(u[good], observed[good], 1)
        consistent = good & (abs(observed - np.polyval(fit, u)) < 1.8)
        if consistent.mean() < 0.67:
            continue
        slope, level = np.polyfit(u[consistent], observed[consistent], 1)
        results.append(
            Boundary(
                *(
                    round(float(z), 6)
                    for z in (
                        level,
                        slope,
                        consistent.mean(),
                        np.minimum(local.max(0), 0.32).mean(),
                    )
                )
            )
        )
    return results


def pair(rgb, uv, scale, prior=None):
    if (
        rgb.shape != (480, 640, 3)
        or rgb.dtype != np.uint8
        or not np.isfinite(scale)
        or not 85 < scale < 260
    ):
        raise Blocked("Uncalibrated image or support size")
    x, y = map(round, uv)
    high = lines(rgb, x, y, scale, -1)
    low = lines(rgb, x, y, scale, 1)
    pairs = []
    for a in high:
        for b in low:
            span = (b.y - a.y) / scale
            if not 1.21 < span < 1.57:
                continue
            merit = (
                a.strength * a.coverage
                + b.strength * b.coverage
                - 0.48 * abs(span - 1.38)
                - 0.3 * abs(a.slope - b.slope)
            )
            if prior:
                merit -= 1.6 * (abs(a.y - prior[0].y) + abs(b.y - prior[1].y)) / scale
            pairs.append((merit, a, b))
    if not pairs:
        return None
    _, a, b = max(pairs, key=lambda p: p[0])
    return a, b


def risk(pair, prior, scale):
    if pair is None:
        return "unconfirmed"
    a, b = pair
    if max(abs(a.slope), abs(b.slope)) > 0.07 or abs(a.slope - b.slope) > 0.055:
        return "angle"
    if prior:
        delta = [(p.y - q.y) / scale for p, q in zip(pair, prior, strict=True)]
        if max(map(abs, delta)) > 0.055 or abs(delta[0] - delta[1]) > 0.045:
            return "shift"
    return "steady"


def observe(obs, leg, prior=None):
    side = leg.arm.side
    state = obs["state"]
    _, pos, r = sensors(state, side)
    centre = pos + PAD * r[:, 0]
    camera = wrist(state, side)
    scale = (
        leg.source.width
        * camera.focal
        / float((centre - camera.eye) @ camera.basis[:, 2])
    )
    rgb = obs["vision"]["cam_" + side + "_wrist"]["color"]
    result = pair(rgb, camera.project(centre), scale, prior)
    return result, risk(result, prior, scale)
