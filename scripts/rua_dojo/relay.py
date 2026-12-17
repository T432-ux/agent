"""Table handoff when a target cannot be reached from a single arm.

The handoff uses a free patch between the two measured mounts. It is not an
object ID. After release one must observe and bind the part again before
moving the other arm.
"""

from dataclasses import dataclass, replace
import math

import numpy as np

from .arm import Blocked, TABLE
from .trajectory import plan


@dataclass(frozen=True)
class Handoff:
    first: object
    proposed: object
    expected: object


def bridge(arms, source, target, floor, visible):
    left, right = arms
    lateral = right.base[:2] - left.base[:2]
    centre = left.base[:2] + 0.5 * lateral
    width = float(np.linalg.norm(lateral))
    if width < 0.30:
        raise Blocked("No shared working area")
    across = lateral / width
    forward = np.array([-across[1], across[0]])
    choices = []
    for reach in (0.46, 0.40, 0.53, 0.60):
        for offset in (0.0, -0.066, 0.066):
            pt = tuple(centre + width * (forward * reach + across * offset))
            clearance = min(
                math.dist(p.xy, pt) - 0.72 * (p.width + source.width)
                for p in (source, target, *visible)
            )
            if clearance < 0.080:
                continue
            orient = math.atan2(across[1], across[0])
            candidate = replace(source, xy=pt, yaw=orient)
            try:
                first = plan(arms, source, candidate, TABLE)
                second = plan(arms, candidate, target, floor)
            except Blocked:
                continue
            if first.arm.side == second.arm.side:
                continue
            if first.place.tilt > 0.12 or second.pick.tilt > 0.12:
                continue
            value = first.cost + second.cost - 0.45 * min(clearance, 0.22)
            choices.append((value, Handoff(first, second, candidate)))
    if not choices:
        raise Blocked("No measured handoff to reachable support")
    return min(choices, key=lambda pair: pair[0])[1]


def select_route(arms, source, target, floor, visible):
    try:
        direct = plan(arms, source, target, floor)
    except Blocked:
        direct = None
    if direct is not None and max(direct.pick.tilt, direct.place.tilt) <= 0.24:
        return direct, None
    try:
        cross = bridge(arms, source, target, floor, visible)
    except Blocked:
        if direct is not None:
            return direct, None
        raise
    return cross.first, cross
