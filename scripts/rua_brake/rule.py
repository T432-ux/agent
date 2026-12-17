"""Bound a final contact using the latest visible face or a fixed geometric margin."""

from math import isfinite, pi
import numpy as np
from rua_dojo.arm import Blocked, wrap
from rua_glide.route import HIGH, aside, clear
from rua_steer.edges import axis
from rua_steer.route import LOW, reach, tail, target


def offset(points, amount):
    """Fade in a fixed correction over the approach, keeping the initial point."""
    if len(points) < 7 or points.shape[1:] != (3,) or not np.isfinite(points).all():
        raise Blocked("Unbounded path")
    if not 0 <= amount <= 0.005:
        raise Blocked("Invalid clearance correction")
    path = points.copy()
    for i, (_, _, yaw) in enumerate(points):
        path[i, :2] -= axis(yaw) * min(i / 4, 1) * amount
    return path


def adjusted(sweep, margin):
    if margin == 0:
        return sweep.points, False
    shortened = offset(sweep.points, margin)
    try:
        _, n, roll = reach(sweep.arm, shortened)
    except Blocked:
        return sweep.points, False
    if n != len(shortened) - 1 or abs(roll - sweep.roll) > 0.0001:
        return sweep.points, False
    return shortened, True


def may_return(arm, pose, q):
    """Check the newly shortened return from the observed configuration."""
    a = pose[2]
    loc = tail(pose[:2], a)
    try:
        low = target(arm, loc, LOW, a, q[-1])
        high = target(arm, loc, HIGH, a, low[-1])
        return bool(clear(arm, high, aside(arm)))
    except Blocked:
        return False


def qualifies(watch, angle_left):
    if watch["status"] != "seen":
        return False
    raw = [
        watch[k] for k in ("covered", "area", "colour", "cross_mm", "along_mm", "turn")
    ]
    if not all(map(isfinite, [*raw, angle_left])):
        return False
    return bool(
        0 < watch["area"]
        and watch["colour"] >= watch["area"] * 0.50
        and watch["covered"] >= watch["colour"] * 0.86
        and abs(watch["cross_mm"]) <= 12
        and abs(watch["turn"]) <= 0.11
        and abs(wrap(angle_left, 2 * pi)) <= 0.075
        and -1.2 <= watch["along_mm"] <= 12
    )
