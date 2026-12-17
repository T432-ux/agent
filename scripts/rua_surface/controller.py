"""A shared simulator menu with active viewing and material-independent grasp checks."""

from dataclasses import replace
from itertools import permutations
import math

import numpy as np

from rua_dojo.arm import Arm, Blocked, SIDES, TABLE
from rua_dojo.trajectory import plan, vertical
from rua_dojo.visibility import reveal
from rua_dojo_follow.relay import choose, level
from rua_glide.route import aside
from rua_panel.controller import Controller as Panel
from rua_pulse.controller import Controller as Press
from rua_revision.checkpoint import profile
from rua_steer.controller import Controller as Slide
from .menu import checked, decide, review
from .motion import check
from .outline import detect
from .tracking import fresh


def frame(obs):
    return obs["vision"]["cam_head"]["color"]


def sequence(arms, cmd, items):
    if cmd.operator != "U":
        return cmd.refs
    if not 2 <= len(cmd.refs) <= 4:
        raise Blocked("Unbounded selection")
    valid = []
    for order in permutations(cmd.refs):
        support = items[order[0]]
        floor = TABLE + support.height
        cost = 0.0
        # Minimise extra exchanges without changing the requested set.
        for j, key in enumerate(order[1:]):
            src = items[key]
            pending = [items[k] for k in order[j + 2 :]]
            try:
                route, via = choose(arms, src, support, floor, pending)
            except Blocked:
                break
            cost += route.cost + (via.proposed.cost + 1.5 if via else 0.0)
            cost += max(0.0, src.width - support.width) * 8.0
            floor += src.height
        else:
            valid.append((cost, order))
    if not valid:
        raise Blocked("No complete reachable sequence")
    return min(valid)[1]


class Controller(Panel):
    def __init__(self, *args, decide=decide, reconsider=review, **kwargs):
        super().__init__(*args, decide=decide, reconsider=reconsider, **kwargs)

    def program(self, rgb, items):
        if not items:
            raise Blocked("No supported three-dimensional surface")
        args = rgb, items, self.instruction, profile(self.release)
        answer = self.decide(*args)
        self.mark("decision", response=answer)
        if answer["text"] == "X":
            raise Blocked("Model abstained")
        try:
            return checked(answer["text"], items, self.instruction, self.choice)
        except Blocked as exc:
            self.mark("conflict", detail=str(exc))
        revised = self.reconsider(*args)
        self.mark("review", response=revised)
        return checked(revised["text"], items, self.instruction, self.choice)

    def observe(self, obs, arm, support, plane, grip):
        try:
            current = fresh(frame(obs), support, plane)
            if math.dist(current.xy, support.xy) < 0.008 and current.residual < 0.43:
                return obs, current
            self.mark("uncertain", measurement=current.dump())
        except Blocked as exc:
            self.mark("occluded", detail=str(exc))
        q, _ = arm.measured(obs["state"])
        waypoint, margin = reveal(arm, q, support, plane + support.height)
        self.mark("seek", margin=margin)
        obs = yield from self.drive(
            obs, arm, "seek", waypoint, grip, dwell=2, rate=0.075
        )
        self.sample(obs)
        current = fresh(frame(obs), support, plane)
        return obs, current

    def relocate(self, obs, route, support=None):
        arm = route.arm
        pick, place, top, grip = route.pick, route.place, route.top, route.clamp
        if place and not level(route):
            raise Blocked("Placement tilt out of range")
        self.mark(
            "bind",
            side=arm.side,
            source=route.source.dump(),
            pick=vars(pick),
            place=vars(place) if place else None,
            top=top,
            clamp=grip,
        )
        above = yield from self.drive(
            obs, arm, "approach", pick.at(arm, top), 1.0, dwell=1
        )
        obs = yield from self.straight(above, arm, "lower", pick, pick.low, 1.0)
        closed = yield from self.drive(
            obs, arm, "close", pick.at(arm, pick.low), grip, dwell=5, close=True
        )
        obs = yield from self.straight(closed, arm, "lift", pick, top, grip, dwell=3)
        proof = check(above, closed, obs, arm.side, route.source, pick)
        self.mark("lift", proof=proof, elevated=True, seen=proof["held"])
        if not proof["held"]:
            raise Blocked("No matched movement in the wrist image")
        if place is None:
            obs = yield from self.drive(
                obs, arm, "hold", pick.at(arm, top), grip, dwell=7
            )
            stable = check(above, closed, obs, arm.side, route.source, pick)
            self.mark("held", proof=stable)
            if not stable["held"] or stable["height"] < 0.100:
                raise Blocked("No sustained lift")
            return obs, None
        if support:
            obs, measured = yield from self.observe(
                obs, arm, support, place.floor - support.height, grip
            )
            drift = math.dist(measured.xy, place.xy)
            self.mark("recheck", distance=drift, measurement=measured.dump())
            if drift > 0.012:
                raise Blocked("Unstable assembly")
            if drift > 0.0025:
                place = vertical(
                    arm,
                    measured.xy,
                    measured.yaw,
                    place.floor,
                    top,
                    pick.offset + 0.005,
                    place=True,
                )
                if place.tilt > 0.32:
                    raise Blocked("Replanned placement tilt out of range")
                self.mark("rebind", goal=vars(place))
        obs = yield from self.drive(
            obs, arm, "carry", place.at(arm, top), grip, dwell=2, rate=0.101
        )
        obs = yield from self.straight(obs, arm, "deposit", place, place.low, grip)
        obs = yield from self.drive(
            obs, arm, "release", place.at(arm, place.low), 1.0, dwell=4, close=True
        )
        obs = yield from self.straight(obs, arm, "withdraw", place, top, 1.0)
        obs = yield from self.drive(obs, arm, "clear", aside(arm), 1.0, dwell=2)
        self.sample(obs)
        target = replace(route.source, xy=place.xy, yaw=place.normal)
        new = fresh(frame(obs), target, place.floor, travel=0.024)
        drift = math.dist(new.xy, place.xy)
        self.mark("placement", measurement=new.dump(), error=drift, floor=place.floor)
        if support and drift > 0.43 * min(support.width, route.source.width):
            raise Blocked("Insufficient support overlap")
        return obs, new

    def home(self, obs, arms):
        for arm in arms:
            obs = yield from self.drive(obs, arm, "return", arm.home, 1.0, dwell=2)
        for arm in arms:
            if np.max(np.abs(arm.measured(obs["state"])[0] - arm.home)) > 0.035:
                raise Blocked("Arm did not return to its original pose")
        return obs

    def handle(self, obs):
        # Preserve the original arm bases and rest poses for the full exchange.
        arms = [Arm.observe(k, obs["state"]) for k in SIDES]
        self.mark(
            "survey",
            mounts={a.side: dict(home=a.home, base=a.base, yaw=a.yaw) for a in arms},
        )
        for arm in arms:
            obs = yield from self.drive(obs, arm, "park", aside(arm), 1.0, dwell=2)
        self.sample(obs)
        try:
            items = detect(frame(obs))
            self.mark("initial", surfaces={k: v.dump() for k, v in items.items()})
            cmd = self.program(frame(obs), items)
            order = sequence(arms, cmd, items)
        except Blocked:
            yield from self.home(obs, arms)
            raise
        self.mark("program", operation=cmd.operator, order=order)
        if cmd.operator == "H":
            route = plan(arms, items[order[0]])
            yield from self.relocate(obs, route)
            self.mark("finish_hold")
            return
        base = support = items[order[0]]
        floor = TABLE + base.height
        for j, key in enumerate(order[1:]):
            src = items[key] if not j else fresh(frame(obs), items[key])
            other = [items[k] for k in order[j + 2 :]]
            route, relay = choose(arms, src, support, floor, other)
            if relay:
                self.mark(
                    "propose_handoff",
                    xy=list(relay.expected.xy),
                    next_arm=relay.proposed.arm.side,
                )
                obs, src = yield from self.relocate(obs, route)
                support = fresh(frame(obs), support, floor - support.height)
                self.mark(
                    "handoff",
                    measurement=src.dump(),
                    support=support.dump(),
                    error=math.dist(src.xy, relay.expected.xy),
                )
                route = plan([relay.proposed.arm], src, support, floor)
            obs, support = yield from self.relocate(obs, route, support)
            if math.dist(support.xy, base.xy) > 0.45 * base.width:
                raise Blocked("Cumulative displacement of the assembly")
            floor += support.height
        self.mark(
            "assembled", height=floor - TABLE, offset=math.dist(base.xy, support.xy)
        )
        yield from self.home(obs, arms)
        self.mark("finish_stack")

    def run(self, obs):
        self.sample(obs)
        result = self.open_menu(frame(obs), self.instruction, profile(self.release))
        self.choice = result["text"]
        if self.choice == "P":
            self.slide = result
            yield from Slide.run(self, obs)
            return
        self.mark("select", response=result)
        if self.choice == "K":
            yield from Press.run(self, obs)
        elif self.choice in ("S", "H"):
            yield from self.handle(obs)
        else:
            raise Blocked("No complete tool selected")
