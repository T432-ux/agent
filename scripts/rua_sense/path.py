"""A square can be pinched across its other pair of faces if the fingers fit."""

from dataclasses import replace
from math import copysign, pi

import numpy as np
from rua_dojo.arm import Blocked, TABLE


def collisions(arm, pick, others):
    q = pick.at(arm, pick.low)
    axis = arm.fk(q)[1][:2, 1]
    axis = axis / np.linalg.norm(axis)
    risk = []
    for other in others:
        delta = np.subtract(other.xy, pick.xy)
        along = abs(delta @ axis)
        across = abs(delta @ [-axis[1], axis[0]])
        half = 0.71 * other.width
        if along < 0.055 + half and across < 0.014 + half:
            risk.append(dict(xy=other.xy, along=float(along), across=float(across)))
    return risk


def choose_axis(route, others):
    arm, pick = route.arm, route.pick
    risk = collisions(arm, pick, others)
    if not risk:
        return route, []
    if pick.tilt != 0 or abs(route.source.width - route.source.height) > 0.001:
        raise Blocked("No clear vertical grasp between neighbours")
    alt = replace(pick, roll=pick.roll - copysign(pi / 2, pick.roll))
    if collisions(arm, alt, others):
        raise Blocked("Both finger directions approach a neighbouring solid")
    for height in np.linspace(alt.low, route.top, 15):
        if arm.clearance(alt.at(arm, height), 0.044) - (alt.floor - TABLE) < 0.001:
            raise Blocked("Insufficient clearance for second axis")
    return replace(route, pick=alt), risk
