"""Reserve two distinct positions from an observed supporting patch, allowing for handles."""

from dataclasses import dataclass
from math import dist
import numpy as np

from servo import Refusal


@dataclass(frozen=True)
class Shape:
    xy: tuple
    radius: float
    height: float
    extent: tuple


@dataclass(frozen=True)
class Pair:
    sites: tuple
    radii: tuple
    gap: float
    normal: tuple
    clearance: tuple
    coverage: tuple


def unit(k):
    angle = k * np.pi / 18
    return np.array([np.cos(angle), np.sin(angle)])


def local(points, xy, radius):
    close = points[abs(points[:, 0] - xy[0]) <= radius]
    close = close[abs(close[:, 1] - xy[1]) <= radius]
    return close[np.linalg.norm(close[:, :2] - xy, axis=1) <= radius]


def profile(cloud, item, table):
    height = item.top - table
    if item.ring or not (0.035 <= height <= 0.25 and item.width <= 0.073):
        raise Refusal("No compatible upright grasp")
    pts = local(cloud, item.xy, 0.101) - np.r_[item.xy, table]
    pts = pts[(pts[:, 2] > 0.007) & (pts[:, 2] < height + 0.006)]
    low = pts[pts[:, 2] < 0.32 * height]
    if len(pts) < 110 or len(low) < 30:
        raise Refusal("The base is not visible")
    bottom = np.linalg.norm(low[:, :2], axis=1)
    radius = float(np.percentile(bottom, 97))
    if (
        not 0.014 < radius < 0.059
        or np.percentile(bottom, 97) - np.percentile(bottom, 30) > 0.013
    ):
        raise Refusal("Insufficient support for a round base")
    projections = pts[:, :2] @ np.array([unit(i) for i in range(36)]).T
    widths = np.maximum(np.percentile(projections, 99.4, axis=0), radius)
    return Shape(tuple(item.xy), radius, float(height), tuple(map(float, widths)))


def consistent(first, last):
    if (
        dist(first.xy, last.xy) > 0.008
        or abs(first.height - last.height) > 0.004
        or abs(first.radius - last.radius) > 0.003
        or np.percentile(np.abs(np.subtract(first.extent, last.extent)), 90) > 0.007
    ):
        raise Refusal("Inconsistent body profiles")


def tiles(data, center, level):
    close = local(data, center, 0.21)
    face = close[abs(close[:, 2] - level) < 0.0065, :2] - center
    above = close[close[:, 2] > level + 0.009]
    grid = np.histogram2d(*face.T, bins=80, range=((-0.20, 0.20),) * 2)[0] > 0
    return grid, above


CENTERS = np.mgrid[-0.1975:0.198:0.005, -0.1975:0.198:0.005].transpose(1, 2, 0)


def fractions(mask, offset, radius):
    distance = np.linalg.norm(CENTERS - offset, axis=-1)
    return tuple(float(mask[distance < r].mean()) for r in (radius * 0.47, radius))


def inside(coverage):
    inner, outer = coverage
    return inner >= 0.94 and outer >= 0.78


def reserve(parts, base, clouds):
    """Project both measured silhouettes along candidate separating axes."""
    if base.form != "plane" or not 0.09 <= base.width <= base.length <= 0.40:
        raise Refusal("No single open plane")
    first, second = parts
    if (
        min(dist(p.xy, base.xy) for p in parts) < 0.125
        or dist(first.xy, second.xy) < 0.135
    ):
        raise Refusal("Unresolved footprints")
    maps = [tiles(cloud, base.xy, base.level) for cloud in clouds]
    radii = tuple(p.radius for p in parts)
    choices = []
    for i in range(36):
        n = unit(i)
        sides = first.extent[(i + 18) % 36], second.extent[i]
        spread = sum(sides) + 0.014
        if spread > base.length:
            continue
        delta = (sides[0] - sides[1]) / 2
        offsets = [n * (spread * 0.5 + delta), -n * (spread * 0.5 - delta)]
        positions = tuple(tuple(map(float, np.asarray(base.xy) + o)) for o in offsets)
        if max(abs(v) for xy in positions for v in xy) > 0.39:
            continue
        coverage = []
        for offset, p, xy in zip(offsets, parts, positions, strict=True):
            for mask, obstacles in maps:
                coverage.append(fractions(mask, offset, p.radius))
                if len(local(obstacles, xy, p.radius + 0.004)) > 6:
                    coverage.append((0.0, 0.0))
        if not all(map(inside, coverage)):
            continue
        distance = sum(dist(s.xy, q) for s, q in zip(parts, positions, strict=True))
        cost = (
            spread + 0.5 * (1 - min(c[1] for c in coverage)) * 0.04 + distance * 0.025
        )
        choices.append(
            (
                cost,
                Pair(
                    positions,
                    radii,
                    spread,
                    tuple(map(float, n)),
                    sides,
                    tuple(coverage),
                ),
            )
        )
    if not choices:
        raise Refusal("Insufficient unoccupied, visible support for both objects")
    return min(choices, key=lambda x: x[0])[1]


def locate(cloud, predicted, top):
    """Recover the high contact surface near its expected height after releasing it."""
    p = local(cloud, predicted, 0.026)
    p = p[abs(p[:, 2] - top) < 0.006]
    if len(p) < 12:
        raise Refusal("Missing top after release")
    xy = tuple(map(float, np.median(p[:, :2], axis=0)))
    if dist(xy, predicted) > 0.020:
        raise Refusal("Material shifted beyond the supported region")
    return xy


def refine(pair, base, first, clouds):
    """Use the first object's *observed* location and an empty, measured second site."""
    axis = np.array(pair.normal)
    goal = np.array(pair.sites[1])
    margin = pair.gap - 0.008
    maps = [tiles(cloud, base.xy, base.level) for cloud in clouds]
    trials = []
    for shift in [0, 0.003, -0.003, 0.006, -0.006, 0.009, -0.009, 0.012, -0.012]:
        for side in [0, 0.005, -0.005, 0.010, -0.010]:
            xy = goal + shift * axis + np.array([-axis[1], axis[0]]) * side
            gap = (np.array(first) - xy) @ axis
            if gap < margin:
                continue
            obs = [
                (
                    fractions(mask, xy - base.xy, pair.radii[1]),
                    len(local(tall, xy, pair.radii[1] + 0.004)),
                )
                for mask, tall in maps
            ]
            if any(not inside(c) or hits > 6 for c, hits in obs):
                continue
            trials.append(
                (
                    dist(goal, xy) + 0.35 * abs(gap - pair.gap),
                    dict(
                        xy=tuple(map(float, xy)),
                        margin=float(gap - sum(pair.clearance)),
                        coverage=obs,
                    ),
                )
            )
    if not trials:
        raise Refusal("Could not confirm the second site after the first transfer")
    return min(trials, key=lambda x: x[0])[1]
