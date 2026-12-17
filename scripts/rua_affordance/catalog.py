"""Measured references for a shared set of table, fixture and vessel operations.

All coordinates in metres, agentview right = +Y and front = +X in LIBERO.
Neither the pose estimator nor its choice of regions sees a task descriptor.
"""

from dataclasses import asdict, dataclass
import math

import cv2
import numpy as np
from scipy.spatial.transform import Rotation

from rails import measure_pulls
from rings import Rim, detect, project
from sensing import measure
from servo import Refusal


@dataclass(frozen=True)
class Feature:
    form: str
    xy: tuple
    top: float
    level: float
    length: float
    width: float
    yaw: float
    normal: tuple = ()
    ring: Rim | None = None

    def dump(self):
        return asdict(self)


@dataclass(frozen=True)
class Scene:
    table: float
    step: int
    items: dict

    def dump(self):
        return dict(
            table=self.table,
            step=self.step,
            items={k: v.dump() for k, v in self.items.items()},
        )


def clear_arm(cloud, hand):
    local = (cloud - hand[:3]) @ Rotation.from_quat(hand[3:7]).as_matrix()
    own = (
        (local[..., 2] > -0.245)
        & (local[..., 2] < 0.017)
        & (abs(local[..., 0]) < 0.070)
        & (abs(local[..., 1]) < 0.115)
    )
    return ~own


def horizontal(points, table):
    """Exposed broad planes, including those joined to other surfaces in projection."""
    heights = np.rint((points[:, 2] - table) * 1000).astype(int)
    z, n = np.unique(heights, return_counts=True)
    accepted = []
    for j in np.argsort(-n):
        if n[j] < 1000:
            break
        if z[j] < 15 or any(abs(k - z[j]) < 4 for k in accepted):
            continue
        accepted.append(z[j])
        level = points[np.abs(heights - z[j]) < 3]
        ij = np.rint(level[:, :2] * 500).astype(int) + 225
        grid = np.zeros((451, 451), np.uint8)
        grid[tuple(ij.T)] = 1
        k, label, stats, _ = cv2.connectedComponentsWithStats(
            cv2.dilate(grid, np.ones((3, 3), np.uint8))
        )
        ids = label[tuple(ij.T)]
        for i in range(1, k):
            if min(stats[i, 2:4]) < 42:
                continue
            part = level[ids == i]
            center, sides, degrees = cv2.minAreaRect(part[:, :2].astype(np.float32))
            width, length = sorted(sides)
            if (
                not 0.095 < width <= length < 0.40
                or stats[i, 4] < length * width * 100000
            ):
                continue
            yaw = math.radians(degrees) + (math.pi / 2 if sides[0] < sides[1] else 0)
            yaw = (yaw + math.pi / 2) % math.pi - math.pi / 2
            height = float(np.median(part[:, 2]))
            yield Feature(
                "plane", center, height, height, float(length), float(width), yaw
            )


def observe(frame, hand):
    table, rims = detect(frame)
    cloud = frame.points()
    inside = (
        (np.abs(cloud[:, :, :2]).max(2) < 0.44)
        & (cloud[:, :, 2] > table + 0.005)
        & (cloud[:, :, 2] < table + 0.36)
    )
    points = cloud[inside]
    points = points[clear_arm(points, hand)]
    found = []
    for p in measure_pulls(cloud, table):
        found.append(
            Feature(
                "pull",
                p.xyz[:2],
                p.xyz[2],
                p.xyz[2],
                p.length,
                p.radius * 2,
                math.atan2(-p.normal[0], p.normal[1]),
                p.normal,
            )
        )
    for r in rims.values():
        if r.radius < 0.034 or r.coverage < 18 or abs(r.top - table) < 0.012:
            continue
        found.append(
            Feature(
                "rim", r.xy, r.top, r.basin, 2 * r.radius, 2 * r.radius, 0.0, ring=r
            )
        )
    for f in sorted(horizontal(points, table), key=lambda s: -s.top):
        if any(
            s.form == "plane"
            and math.dist(s.xy, f.xy) < 0.033
            and abs(s.top - f.top) < 0.012
            for s in found
        ):
            continue
        if not any(
            r.ring
            and math.dist(r.xy, f.xy) < 0.8 * r.ring.radius
            and abs(r.level - f.level) < 0.025
            for r in found
        ):
            found.append(f)
    for p in measure(frame, 1).patches.values():
        if p.clipped or p.length > 0.205 or p.width < 0.011 or p.top < table + 0.020:
            continue
        if any(
            (r.form == "rim" and math.dist(r.xy, p.xy) < r.width * 0.61)
            or (
                r.form == "plane"
                and math.dist(r.xy, p.xy) < r.width / 2
                and p.top < r.level + 0.022
            )
            or (r.form == "pull" and math.dist(r.xy, p.xy) < 0.058)
            for r in found
        ):
            continue
        if not clear_arm(np.r_[p.xy, p.top], hand):
            continue
        form = "pinch"
        if (
            p.length > 2.25 * p.width
            and p.top - table < 0.1
            and 0.012 < p.width <= 0.052
        ):
            form = "tab"
        if p.length < 0.043 and p.top - table > 0.09:
            form = "stem"
            band = points[
                (points[:, 2] > p.top - 0.027) & (points[:, 2] < p.top - 0.017)
            ]
            radius = np.linalg.norm(band[:, :2] - p.xy, axis=1)
            near = radius[radius < 0.058]
            if len(near) > 30 and np.median(near) > 0.018:
                form = "cap"
        if 0.076 < p.width <= p.length < 0.138 and p.length < 1.08 * p.width:
            # A deep vessel may have an occluded floor. Expose its top for
            # reference, but do not pretend its interior depth was observed.
            form = "wide"
        found.append(
            Feature(
                form,
                tuple(map(float, p.xy)),
                float(p.top),
                table,
                float(p.length),
                float(p.width),
                float(p.yaw),
            )
        )
    found.sort(key=lambda a: (round(20 * a.xy[1]), -a.top, a.xy[0]))
    if not found or len(found) > 20:
        raise Refusal("Ambiguous number of measured regions")
    return Scene(table, frame.step, {chr(65 + i): f for i, f in enumerate(found)})


def pixel(frame, item):
    return tuple(int(round(x)) for x in project(frame, [*item.xy, item.top]))


def bind(scene, old, *, slide=None, radius=0.02):
    """Reject a stale absolute position, or follow one measured axial translation."""
    possible = []
    for k, r in scene.items.items():
        if old.form != r.form or abs(r.top - old.top) > 0.009:
            continue
        if abs(r.length - old.length) > 0.024 or abs(r.width - old.width) > 0.020:
            continue
        if old.normal != r.normal:
            continue
        delta = np.asarray(r.xy) - old.xy
        if slide is None:
            if np.linalg.norm(delta) > radius:
                continue
        else:
            distance = float(delta @ old.normal)
            if (
                not slide[0] <= distance <= slide[1]
                or np.linalg.norm(delta - distance * np.asarray(old.normal)) > radius
            ):
                continue
        possible.append((k, r))
    if len(possible) != 1:
        raise Refusal("Missing or non-unique match after observation")
    return possible[0]
