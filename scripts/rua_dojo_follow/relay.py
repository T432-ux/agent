"""Broaden the search for an unused, reachable patch between two simulated arms."""

from dataclasses import replace
from itertools import permutations
import math
import numpy as np
from rua_dojo.arm import Blocked, TABLE
from rua_dojo.relay import Handoff, select_route
from rua_dojo.trajectory import plan


def patches(arms, source, support, others):
    left, right = arms
    lateral = right.base[:2] - left.base[:2]
    spacing = float(np.linalg.norm(lateral))
    if spacing < 0.30:
        raise Blocked("No shared working area")
    centre = left.base[:2] + 0.5 * lateral
    axis = lateral / spacing
    forward = np.array([-axis[1], axis[0]])
    yaw = math.atan2(axis[1], axis[0])
    result = []
    for advance in (0.37, 0.42, 0.49, 0.56, 0.625, 0.68):
        for offset in (0.0, -0.08, 0.08, -0.14, 0.14):
            xy = tuple(centre + spacing * (advance * forward + offset * axis))
            gap = min(
                math.dist(p.xy, xy) - 0.72 * (p.width + source.width)
                for p in (source, support, *others)
            )
            if gap < 0.080 or abs(xy[0]) > 0.41 or abs(xy[1]) > 0.24:
                continue
            priority = min(0.22, gap) - 0.48 * abs(offset) - 0.56 * abs(advance - 0.47)
            result.append((priority, replace(source, xy=xy, yaw=yaw)))
    return [r[1] for r in sorted(result, key=lambda r: -r[0])]


def level(route):
    return max(route.pick.tilt, route.place.tilt) <= 0.32


def choose(arms, source, support, floor, others):
    """Keep established low-tilt routes. For difficult reaches force a split.

    Independent minimisation of the two legs may silently assign both to
    the same hand. Search pairs of distinct hands and optimise the whole
    route. A steep release can displace the object even at the correct TCP.
    """
    try:
        direct, handoff = select_route(arms, source, support, floor, others)
    except Blocked as exc:
        reason = str(exc)
    else:
        if level(direct) and (not handoff or level(handoff.proposed)):
            return direct, handoff
        reason = "No sufficiently level placement"
    if not 0.022 <= source.width <= 0.077 or not 0.020 <= source.height <= 0.105:
        raise Blocked("Unsupported measured aperture")
    for patch in patches(arms, source, support, others):
        for giver, taker in sorted(
            permutations(arms),
            key=lambda pair: (
                math.dist(pair[0].base[:2], source.xy)
                + math.dist(pair[1].base[:2], support.xy)
            ),
        ):
            try:
                first = plan([giver], source, patch, TABLE)
                if not level(first) or first.place.tilt > 0.12:
                    continue
                second = plan([taker], patch, support, floor)
                if not level(second) or second.pick.tilt > 0.12:
                    continue
            except Blocked:
                continue
            return first, Handoff(first, second, patch)
    raise Blocked(reason)
