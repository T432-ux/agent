"""Simulated reach planning with camera feedback at pick, carry and placement."""

from dataclasses import dataclass, replace
from itertools import permutations
import math

import cv2
import numpy as np

from .arm import Blocked, TABLE, STEP, controls, stride
from .vision import project, remeasure


@dataclass(frozen=True)
class Goal:
    xy: tuple
    floor: float
    normal: float
    tilt: float
    offset: float
    roll: float

    def at(self, arm, height):
        return arm.ik([*self.xy, height], tilt=self.tilt, roll=self.roll)

    @property
    def low(self):
        return self.floor + self.offset


@dataclass(frozen=True)
class Route:
    arm: object
    source: object
    pick: Goal
    place: Goal | None
    top: float
    clamp: float

    @property
    def cost(self):
        theta = self.pick.tilt + (self.place.tilt if self.place else 0)
        turn = abs(self.pick.roll) + (
            abs(self.pick.roll - self.place.roll) if self.place else 0
        )
        dist = math.dist(self.arm.base[:2], self.pick.xy)
        return theta + turn * 0.08 + dist * 0.25


def vertical(arm, xy, normal, floor, top, offset, *, place=False):
    for tilt in np.arange(0, 0.661, 0.04):
        try:
            q = arm.ik([*xy, top], normal, square=True, tilt=tilt)
            g = Goal(tuple(xy), floor, normal, float(tilt), offset, q[-1])
            low = g.at(arm, g.low)
            clearance = arm.clearance(low, 0.044) - (floor - TABLE)
            if clearance < 0.0015:
                shift = 0.0015 - clearance
                if shift > (0.010 if place else 0.006):
                    continue
                g = replace(g, offset=offset + shift)
                g.at(arm, g.low)
            return g
        except Blocked:
            continue
    raise Blocked("No approach to measured surface")


def plan(arms, piece, base=None, floor=None):
    if not (0.022 <= piece.width <= 0.077 and 0.020 <= piece.height <= 0.105):
        raise Blocked("Unsupported measured aperture")
    relative = float(np.clip(piece.height * 0.50, 0.018, 0.041))
    clamp = float(np.clip(((piece.width * 0.5) - 0.009 + 0.01) / 0.054, 0.18, 0.72))
    holding = base is None
    if holding:
        top = TABLE + relative + 0.136
    else:
        if floor is None or math.dist(piece.xy, base.xy) < 0.065:
            raise Blocked("Too little separation for a second grasp")
        top = max(TABLE + 0.105, floor + relative + 0.048)
    routes = []
    for arm in arms:
        try:
            pick = vertical(arm, piece.xy, piece.yaw, TABLE, top, relative)
            place = (
                None
                if holding
                else vertical(
                    arm, base.xy, base.yaw, floor, top, pick.offset + 0.005, place=True
                )
            )
            routes.append(Route(arm, piece, pick, place, top, clamp))
        except Blocked:
            continue
    if not routes:
        raise Blocked("No supported common reach")
    return min(routes, key=lambda r: r.cost)


def schedule(arms, command, items):
    if command.operator != "U":
        return command.refs
    # Order-free stacking chooses a reachable support without changing membership.
    options = []
    for order in permutations(command.refs):
        target = items[order[0]]
        floor = TABLE + target.height
        cost = 0
        for key in order[1:]:
            try:
                leg = plan(arms, items[key], target, floor)
            except Blocked:
                break
            cost += leg.cost + max(0.0, items[key].width - target.width) * 6
            floor += items[key].height
        else:
            options.append((cost, order))
    if not options:
        raise Blocked("No feasible order for these pieces")
    return min(options)[1]


def pixels(rgb, item, uv, radius):
    x, y = np.rint(uv).astype(int)
    crop = rgb[
        max(0, y - radius) : max(0, y + radius + 1),
        max(0, x - radius) : max(0, x + radius + 1),
    ]
    if not crop.size:
        return 0
    hsv = cv2.cvtColor(crop, cv2.COLOR_RGB2HSV)
    d = np.abs(hsv[:, :, 0].astype(float) - item.hue)
    return int(
        np.count_nonzero(
            (np.minimum(d, 180 - d) < 11) & (hsv[:, :, 1] > 70) & (hsv[:, :, 2] > 35)
        )
    )


def witness(obs, arm, item, goal):
    """Look for the lifted surface near the observed hand and in its own wrist view."""
    _, xyz = arm.measured(obs["state"])
    head = obs["vision"]["cam_head"]["color"]
    wrist = obs["vision"]["cam_" + arm.side + "_wrist"]["color"]
    held = pixels(head, item, project(xyz), 21)
    start = pixels(head, item, project([*item.xy, TABLE + item.height * 0.5]), 14)
    close = pixels(wrist, item, (320, 280), 118)
    return dict(
        hand=held,
        origin=start,
        wrist=close,
        xyz=xyz.tolist(),
        elevated=bool(xyz[2] > goal.low + 0.047),
        seen=bool(held >= 12 or close >= 90),
    )


class Servo:
    """Cooperative local servo. Sends a single bounded action at each observation."""

    def __init__(self):
        self.phase = "initial"
        self.notes = []
        self.t = 0

    def mark(self, event, **fields):
        self.notes.append(dict(tick=self.t, event=event, **fields))

    def drive(
        self,
        obs,
        arm,
        phase,
        target,
        grip,
        *,
        dwell=1,
        rate=STEP,
        close=False,
        limit=45,
    ):
        self.phase = phase
        steady = 0
        for i in range(limit):
            current, xyz = arm.measured(obs["state"])
            delta = float(np.max(np.abs(target - current)))
            if delta < (0.012 if close else 0.018):
                steady += 1
            else:
                steady = 0
            if steady > dwell:
                self.mark(
                    "arrive", phase=phase, side=arm.side, error=delta, xyz=xyz.tolist()
                )
                return obs
            q = stride(current, target, rate)
            if arm.clearance(q, 0.044) < 0.00015:
                raise Blocked("Finger path below table clearance")
            obs = yield controls(obs["state"], arm.side, q, grip)
        raise Blocked("Joint settling timeout on " + phase)

    def straight(self, obs, arm, phase, goal, z, grip, *, dwell=1):
        """Use measured height for short increments, with fixed XY and orientation."""
        self.phase = phase
        for _ in range(32):
            current, xyz = arm.measured(obs["state"])
            if abs(z - xyz[2]) < 0.005:
                return (
                    yield from self.drive(
                        obs,
                        arm,
                        phase,
                        goal.at(arm, z),
                        grip,
                        dwell=dwell,
                        rate=0.045,
                        close=True,
                    )
                )
            # Cover the clear part of a vertical stroke faster. Retain a
            # shorter final approach near the support. Replan on each frame.
            down = 0.012 if xyz[2] - z < 0.023 else 0.019
            up = 0.014 if xyz[2] - goal.low < 0.012 else 0.021
            next_z = xyz[2] + np.clip(z - xyz[2], -down, up)
            q = stride(current, goal.at(arm, next_z), 0.102)
            if arm.clearance(q, 0.044) < 0.00015:
                raise Blocked("Vertical stroke lost clearance")
            obs = yield controls(obs["state"], arm.side, q, grip)
        raise Blocked("Vertical motion timeout on " + phase)

    def transfer(self, obs, route, support=None):
        arm = route.arm
        pick, place, top, grip = route.pick, route.place, route.top, route.clamp
        self.mark(
            "bind",
            source=route.source.dump(),
            side=arm.side,
            pick=vars(pick),
            place=vars(place) if place else None,
            top=top,
            clamp=grip,
        )
        obs = yield from self.drive(
            obs, arm, "approach", pick.at(arm, top), 1.0, dwell=1
        )
        obs = yield from self.straight(obs, arm, "lower", pick, pick.low, 1.0)
        obs = yield from self.drive(
            obs, arm, "close", pick.at(arm, pick.low), grip, dwell=5, close=True
        )
        obs = yield from self.straight(obs, arm, "lift", pick, top, grip, dwell=3)
        evidence = witness(obs, arm, route.source, pick)
        self.mark("lift", **evidence)
        if not evidence["elevated"] or not evidence["seen"]:
            raise Blocked("Lift unconfirmed")
        if place is None:
            obs = yield from self.drive(
                obs, arm, "hold", pick.at(arm, top), grip, dwell=7
            )
            return obs
        if support is not None:
            try:
                fresh = remeasure(
                    obs["vision"]["cam_head"]["color"],
                    support,
                    place.floor - support.height,
                )
            except Blocked:
                from .visibility import reveal

                q, _ = arm.measured(obs["state"])
                waypoint, margin = reveal(arm, q, support, place.floor)
                self.mark("seek", margin=margin)
                obs = yield from self.drive(
                    obs, arm, "seek", waypoint, grip, dwell=2, rate=0.075
                )
                self.sample(obs)
                fresh = remeasure(
                    obs["vision"]["cam_head"]["color"],
                    support,
                    place.floor - support.height,
                )
            delta = math.dist(fresh.xy, place.xy)
            # A finger across the initial silhouette can hide both the upper
            # face and the true centre. Repeat the height check as well as XY.
            dz = fresh.height - support.height
            self.mark(
                "recheck", distance=delta, vertical_change=dz, measurement=fresh.dump()
            )
            if abs(dz) > 0.026:
                raise Blocked("Inconsistent new surface height")
            if delta > 0.006 or abs(dz) > 0.005:
                landing = place.floor + (dz if abs(dz) > 0.005 else 0.0)
                if top < landing + pick.offset + 0.019:
                    raise Blocked("Insufficient carry clearance after recheck")
                place = vertical(
                    arm,
                    fresh.xy,
                    fresh.yaw,
                    landing,
                    top,
                    pick.offset + 0.005,
                    place=True,
                )
                self.mark("rebind", goal=vars(place))
        self.last_landing = place
        obs = yield from self.drive(
            obs, arm, "carry", place.at(arm, top), grip, dwell=2, rate=0.101
        )
        obs = yield from self.straight(obs, arm, "deposit", place, place.low, grip)
        obs = yield from self.drive(
            obs, arm, "release", place.at(arm, place.low), 1.0, dwell=4, close=True
        )
        obs = yield from self.straight(obs, arm, "withdraw", place, top, 1.0)
        return (yield from self.drive(obs, arm, "reset", arm.home, 1.0, dwell=1))
