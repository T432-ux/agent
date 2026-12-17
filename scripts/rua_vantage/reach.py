"""A bounded alternate lift height for transfers rejected on approach tilt."""

from dataclasses import replace

import numpy as np
from rua_dojo.arm import Blocked, TABLE
from rua_dojo.trajectory import plan, vertical
from rua_dojo_follow.relay import level
from .visibility import path_clear


def lower_transit(arms, source, support, floor):
    """Keep the original tilt limit and both finger and carried-piece clearances.

    Only consider a rejected direct route whose pickup required too much
    lean at the nominal transit height. Do not reinterpret a blocked landing.
    """
    options = []
    for arm in arms:
        try:
            previous = plan([arm], source, support, floor)
        except Blocked:
            continue
        if previous.pick.tilt <= 0.32 or previous.place.tilt > 0.32:
            continue
        for drop in (0.004, 0.008, 0.012, 0.016):
            top = previous.top - drop
            offset = float(np.clip(source.height / 2, 0.018, 0.041))
            try:
                pick = vertical(arm, source.xy, source.yaw, TABLE, top, offset)
                place = vertical(
                    arm,
                    support.xy,
                    support.yaw,
                    floor,
                    top,
                    pick.offset + 0.005,
                    place=True,
                )
                route = replace(previous, top=top, pick=pick, place=place)
                if not level(route) or top < max(
                    pick.low + 0.070, place.low + 0.022, floor + pick.offset + 0.030
                ):
                    continue
                q1, q2 = pick.at(arm, top), place.at(arm, top)
                if not path_clear(arm, q1, q2, floor):
                    continue
                # Check both complete vertical paths, not only the endpoints.
                for goal in (pick, place):
                    for z in np.linspace(goal.low, top, 17):
                        k = goal.at(arm, z)
                        if arm.clearance(k, 0.044) < goal.floor - TABLE + 0.00149:
                            raise Blocked("Revised vertical path would lose clearance")
                options.append((route, previous))
                break
            except Blocked:
                continue
    if not options:
        raise Blocked("No lower transit meeting the original tilt limit")
    return min(options, key=lambda pair: (pair[1].top - pair[0].top, pair[0].cost))
