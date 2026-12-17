"""Orient the distal contact face approximately vertically while steering."""

from math import acos, asin, atan2, cos, hypot, pi, sin, sqrt
import numpy as np

from rua_dojo.arm import (
    Blocked,
    ELBOW,
    LOWER,
    OFFSET,
    PAD,
    TABLE,
    UPPER,
    vector,
    wrap,
    ry,
    rz,
)

# Distances from the two wrist axes to the next joint, in the X5 chain.
PITCH_LINK = 0.06775
YAW_LINK = 0.02895
SLOPE = 0.34


def approach(arm, xy, z, heading, roll=None, *, lean=None):
    """Solve a directed lean and either equivalent pad order analytically."""
    if lean is None:
        lean = SLOPE
    point = vector([*xy, TABLE + z], 3)
    along = rz(heading)
    tip = along @ np.array([sin(lean), 0.0, -cos(lean)])
    normal = along[:, 1]
    wrist = point - arm.base - (PAD + YAW_LINK) * tip
    dist = hypot(*wrist[:2])
    if dist < 0.075 or not 0 <= lean < 0.61:
        raise Blocked("Unsupported wrist reach")
    az = atan2(wrist[1], wrist[0]) + asin(OFFSET / dist)
    radial = rz(-az) @ tip
    pitch = atan2(-radial[2], radial[0])
    twist = -asin(radial[1])
    front = rz(az) @ ry(pitch) @ rz(-twist)
    spin = atan2(normal @ front[:, 2], normal @ front[:, 1])
    if roll is None:
        roll = 0.0
    spin = roll + wrap(spin - roll, pi)
    x = sqrt(dist**2 - OFFSET**2) - 0.02 - PITCH_LINK * cos(pitch)
    h = wrist[2] - 0.1005 + PITCH_LINK * sin(pitch)
    length = hypot(x, h)
    if not 0.075 <= length < UPPER + LOWER - 0.003:
        raise Blocked("Unreachable inclined approach")
    a = atan2(h, x) + acos((length**2 + UPPER**2 - LOWER**2) / (2 * length * UPPER))
    b = atan2(h - UPPER * sin(a), x - UPPER * cos(a))
    shoulder = pi - a
    elbow = shoulder + b - ELBOW
    q = np.array(
        [wrap(az - arm.yaw), shoulder, elbow, shoulder - elbow - pitch, twist, spin]
    )
    if not np.all(np.abs(q) < [2.2, 3.1, 3.1, 2.8, 1.0, 2.96]):
        raise Blocked("Joint bound on inclined approach")
    pos, r = arm.fk(q)
    if (
        np.linalg.norm(pos + PAD * r[:, 0] - point) > 0.0001
        or np.linalg.norm(r[:, 0] - tip) > 0.0001
        or 1 - abs(r[:, 1] @ normal) > 0.0001
        or arm.clearance(q, 0.044) < 0.001
    ):
        raise Blocked("Incorrect pose or low finger clearance")
    return q
