"""If already near a mark, correct one measured component without looping away."""

from math import pi, ceil, hypot
from time import monotonic_ns
import numpy as np
from rua_dojo.arm import Blocked, wrap
from rua_slide.geometry import rectangles, rotation
from rua_span.actuator import scalar
from rua_steer.edges import axis, lateral


def central_plane(part, heading):
    """An exposed strip across the projected centroid, with room for both tips."""
    a, boxes = rectangles(part)
    poses = np.array([p for p, x, y in boxes]) @ rotation(heading)
    sizes = np.array([[x, y] for p, x, y in boxes]) @ np.abs(rotation(a - heading))
    cross = np.linspace(-0.0086, 0.0086, 19)
    span = np.abs(poses[:, 1, None] - cross) <= sizes[:, 1, None]
    seg = np.where(span, (poses[:, 0] - sizes[:, 0])[:, None], np.inf).min(0)
    if not np.isfinite(seg).all() or np.ptp(seg) > 0.0025:
        return None
    return float(np.median(seg))


def align(frame, guide, depth, limit, reach, arms, sweep, now):
    start = frame.pose.center
    body = frame.pose.yaw
    delta = frame.pad.shape.center - start
    if hypot(*delta) > 0.044 or abs(body) > 0.48:
        return None
    a = guide.heading + body
    x = delta @ axis(a)
    y = delta @ lateral(a)
    across = abs(y) > max(0.0035, abs(x)) and abs(body) < 0.20
    if across:
        face = guide.heading + pi / 2
        forward = y > 0
        plane = central_plane(frame.pad.shape, face + (0 if forward else pi))
        if plane is None:
            return None
        distance = abs(y)
        turn = 0.0
        span = 0.0025
    else:
        face = guide.heading
        forward = x >= 0
        plane = guide.plane(forward)
        distance = abs(x)
        if abs(body) > 0.075:
            distance = max(distance, min(0.027, 0.078 * abs(body)))
        turn = float(np.clip(-body, -distance / 0.067, distance / 0.067))
        span = guide.half_span
    if distance < 0.002:
        return None
    heading = face + body + (0 if forward else pi)
    start_xy = start + (plane - depth) * axis(heading)
    steps = max(3, ceil(distance / 0.0022))
    points = [
        [*(start_xy - j * axis(heading)), heading] for j in np.linspace(0.014, 0.0, 5)
    ]
    for u in np.linspace(0.0, 1.0, steps + 1)[1:]:
        curr = heading + u * turn
        pos = start + u * distance * axis(heading + u * turn / 2)
        points.append([*(pos + (plane - depth) * axis(curr)), curr])
    points = np.array(points)
    if len(points) - 1 > limit or np.any(np.abs(points[:, :2]) > [0.54, 0.291]):
        return None
    grip = scalar(span - 0.0023)
    proposals = []
    for arm in arms:
        try:
            score, j, roll = reach(arm, points)
        except Blocked:
            continue
        if j == len(points) - 1:
            proposals.append((score, arm, roll))
    if not proposals:
        return None
    score, arm, roll = max(proposals, key=lambda v: v[0])
    result = sweep(
        arm, points, float(roll), grip, pos, float(wrap(body + turn)), bool(forward)
    )
    return result, dict(
        face=face,
        planes=[plane],
        span=span,
        radius=guide.radius,
        depth=depth,
        slip=0.0,
        trim="cross" if across else "along",
        score=score,
        candidates=1,
        checked=1,
        legs=[[distance if forward else -distance, turn]],
        elapsed_ms=(monotonic_ns() - now) / 1e6,
    )
