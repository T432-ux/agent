"""Search for a supported alternate vertical approach to the same observed surface."""

from dataclasses import replace
from functools import lru_cache
from hashlib import sha256
from importlib.util import find_spec
import math
from pathlib import Path

import numpy as np
from scipy.spatial import ConvexHull

from execute import clearance
from servo import Refusal

GAP = 0.004
PALM = "models/assets/grippers/meshes/panda_gripper/hand.stl"


def mesh():
    return Path(find_spec("robosuite").origin).parent / PALM


def geometry_id():
    return sha256(mesh().read_bytes()).hexdigest()


@lru_cache(maxsize=1)
def swept_palm():
    """Convex hull of the fixed robot palm's collision mesh and its downward sweep.

    The hand mesh is expressed at the flange. The grip site is 97 mm below.
    With a downward hand, local Y and Z reverse. This only checks the approach,
    not the fingers, carried item, remaining arm, or surfaces behind occluders.
    """
    blob = mesh().read_bytes()
    count = int.from_bytes(blob[80:84], "little")
    triangles = np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("tag", "<u2")])
    if len(blob) != count * triangles.itemsize + 84:
        raise ValueError("Invalid hand geometry")
    points = np.frombuffer(blob, offset=84, dtype=triangles)["v"].reshape(-1, 3)
    hand = np.unique(points, axis=0) * [1, -1, -1] + [0, 0, 0.097]
    if not (0.030 < hand[:, 2].min() < 0.033 and 0.20 < np.ptp(hand[:, 1]) < 0.21):
        raise ValueError("Inconsistent gripper frame")
    hull = ConvexHull(np.vstack([hand, hand + [0, 0, 0.45]]))
    return hull.equations.copy()


def nearest_support(cloud, source, grasp_z, table, waypoints):
    """Return a planar wrist offset and yaw. No simulation state or task name."""
    pts = cloud[(cloud[:, 2] > grasp_z + 0.026) & (cloud[:, 2] < table + 0.24)]
    center = np.r_[source.xy, grasp_z]
    pts = pts[np.linalg.norm(pts[:, :2] - source.xy, axis=1) < 0.15] - center
    facets = swept_palm()
    # Do not assume a square is circular. A rotated closing span must fit even
    # when the whole observed rectangle is solid. Limit skew on parallel faces.
    slender = source.length >= 1.4 * source.width
    degrees = (0, 4, -4, 8, -8) if slender else (0, 8, -8, 16, -16, 24, -24, 32, -32)
    room = min(26, math.floor(source.length * 500 - 12)) if slender else 0
    slides = [0] + [s * i for i in range(4, room + 1, 2) for s in (1, -1)]
    along = np.array([math.cos(source.yaw), math.sin(source.yaw)])
    # Smallest change first. An off-centre pinch is allowed along a long face
    # only. Include the offset's projection into the required finger opening.
    trials = sorted((abs(mm) + abs(deg), mm, deg) for mm in slides for deg in degrees)
    for _, mm, deg in trials:
        shift = mm * 0.001
        rot = math.radians(deg)
        span = source.width * abs(math.cos(rot)) + (
            source.length + 2 * abs(shift)
        ) * abs(math.sin(rot))
        if span > 0.074:
            continue
        offset = np.r_[along * shift, 0.0]
        if any(
            np.max(np.abs(xy + offset[:2])) > 0.40
            for xy in [source.xy, *(p[:2] for p in waypoints)]
        ):
            continue
        yaw = source.yaw + rot
        c, s = math.cos(yaw), math.sin(yaw)
        wrist = (pts - offset) @ np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])
        wrist = wrist[(np.abs(wrist[:, 0]) < 0.037) & (np.abs(wrist[:, 1]) < 0.109)]
        if len(wrist):
            distances = wrist @ facets[:, :3].T + facets[:, 3]
            if np.any(distances.max(1) <= GAP):
                continue
        return offset, yaw
    raise Refusal("No supported vertical approach clears the measured palm envelope")


def approach(view, route):
    try:
        return route, clearance(view, route), False
    except Refusal:
        offset, yaw = nearest_support(
            view.frame.points().reshape(-1, 3),
            route.source,
            route.grasp_z,
            view.table,
            route.waypoints,
        )
        return replace(route, source=replace(route.source, yaw=yaw)), offset, True
