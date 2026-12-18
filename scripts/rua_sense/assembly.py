"""Assemble measured parts. Each grasp, handoff and landing has its own observation."""

from dataclasses import replace
import math

from rua_dojo.arm import Arm, Blocked, SIDES, TABLE
from rua_dojo.trajectory import plan, vertical
from rua_dojo_follow.relay import choose, level
from rua_glide.route import aside
from rua_inhand.witness import aperture
from rua_revision.checkpoint import profile
from rua_surface.controller import frame, sequence
from rua_surface.motion import check
from rua_surface.tracking import fresh
from .measure import inspect
from .path import choose_axis


class Assembly:
    def relocate(self, obs, route, support=None):
        if self.choice != "S" or route.place is None:
            return (yield from super().relocate(obs, route, support))
        clear, risk = choose_axis(route, self.adjacent)
        if risk:
            self.mark(
                "other_faces",
                neighbours=risk,
                before=route.pick.roll,
                after=clear.pick.roll,
            )
        self.textured, self.edge = clear, None
        try:
            return (yield from self.stack_leg(obs, clear, support))
        finally:
            self.textured = None
            self.high_view = self.near_view = None

    def stack_leg(self, obs, route, support=None):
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
        self.high_view = above
        self.sample(above)
        obs = yield from self.straight(above, arm, "lower", pick, pick.low, 1.0)
        closed = yield from self.drive(
            obs, arm, "close", pick.at(arm, pick.low), grip, dwell=5, close=True
        )
        obs = yield from self.straight(closed, arm, "lift", pick, top, grip, dwell=3)
        proof = check(above, closed, obs, arm.side, route.source, pick)
        valid = proof["held"]
        if not valid and proof["appeared"] >= 14 and proof["departed"] >= 15:
            self.sample(obs)
            error = aperture(obs["state"], arm.side) - grip
            valid = abs(error) <= 0.15 and self.attached(obs, "lift")
        self.mark("lift", proof=proof, elevated=True, seen=valid)
        if not valid:
            raise Blocked("No matched movement in the wrist image")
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

    def handle(self, obs):
        if self.choice != "S":
            return (yield from super().handle(obs))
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
            rgb = frame(obs)
            items = inspect(
                rgb,
                lambda: self.ground(rgb, self.instruction, profile(self.release)),
                self.mark,
            )
            self.mark("initial", surfaces={k: v.dump() for k, v in items.items()})
            cmd = self.program(frame(obs), items)
            order = sequence(arms, cmd, items)
        except Blocked:
            yield from self.home(obs, arms)
            raise
        self.mark("program", operation=cmd.operator, order=order)
        base = support = items[order[0]]
        floor = TABLE + base.height
        for j, key in enumerate(order[1:]):
            src = items[key] if not j else fresh(frame(obs), items[key])
            other = [items[k] for k in order[j + 2 :]]
            self.adjacent = [
                support,
                *other,
                *[v for k, v in items.items() if k not in order],
            ]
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
