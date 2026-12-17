"""Reobserve uncertain surfaces during an object transfer. Simulation only."""

from dataclasses import replace
from itertools import permutations
import math

from rua_revision.checkpoint import profile
from rua_dojo.agent import Controller as Base
from rua_dojo.arm import Arm, Blocked, SIDES, TABLE
from rua_dojo.consistency import contradiction, validate
from rua_dojo.intent import infer, parse
from rua_dojo.trajectory import plan, schedule, vertical, witness
from rua_dojo.visibility import reveal

from .controls import decode, review
from .photometry import highlights, detect, remeasure
from .relay import choose, level


def view(obs):
    return highlights(obs["vision"]["cam_head"]["color"])


def unreliable(before, fresh):
    """A partly hidden silhouette can have a confident but wrong fitted height."""
    return (
        abs(fresh.width - before.width) > 0.006
        or abs(fresh.height - before.height) > 0.007
        or fresh.residual > 1.1
        or math.dist(fresh.xy, before.xy) > 0.007
    )


def ordering(arms, cmd, items):
    try:
        return schedule(arms, cmd, items)
    except Blocked:
        if cmd.operator != "U":
            raise
    if len(cmd.refs) > 4:
        raise Blocked("Unbounded assembly")
    # The direct search above cannot consider a relay. Unordered commands
    # allow a permutation but never substitution or dropping a member.
    options = []
    for order in permutations(cmd.refs):
        base = items[order[0]]
        floor = TABLE + base.height
        score = 0.0
        for j, k in enumerate(order[1:]):
            try:
                pick, via = choose(
                    arms, items[k], base, floor, [items[h] for h in order[j + 2 :]]
                )
            except Blocked:
                break
            score += (
                pick.cost
                + (via.proposed.cost + 0.6 if via else 0.0)
                + 6 * max(0.0, items[k].width - base.width)
            )
            floor += items[k].height
        else:
            options.append((score, order))
    if not options:
        raise Blocked("No supported assembly order")
    return min(options)[1]


class Controller(Base):
    def __init__(self, release, folder, *, decide=infer, reconsider=review):
        super().__init__(release, folder, decide=decide, reconsider=reconsider)

    def program(self, rgb, items):
        if not items:
            raise Blocked("No graspable surface in initial image")
        args = (rgb, items, self.instruction, profile(self.release))
        answer = self.decide(*args)
        self.mark("decision", response=answer)
        if answer["text"] == "X":
            raise Blocked("Model abstained")
        try:
            candidate = parse(answer["text"], items)
        except Blocked:
            candidate = None
        if candidate and not contradiction(candidate, items, self.instruction):
            return candidate
        self.mark("conflict")
        revised = self.reconsider(*args)
        self.mark("review", response=revised)
        return validate(
            decode(revised["text"], items, self.instruction), items, self.instruction
        )

    def inspect(self, obs, arm, support, place, grip):
        plane = place.floor - support.height
        try:
            measured = remeasure(view(obs), support, plane)
            if not unreliable(support, measured):
                return obs, measured
            self.mark("uncertain", measurement=measured.dump())
        except Blocked:
            self.mark("occluded")
        q, _ = arm.measured(obs["state"])
        raised, margin = reveal(arm, q, support, place.floor)
        self.mark("seek", margin=margin)
        obs = yield from self.drive(obs, arm, "seek", raised, grip, dwell=2, rate=0.075)
        self.sample(obs)
        fresh = remeasure(view(obs), support, plane)
        if (
            fresh.residual > 1.45
            or not 0.68 <= fresh.width / support.width <= 1.46
            or not 0.020 <= fresh.height <= 0.105
        ):
            raise Blocked("Second view does not establish the landing surface")
        return obs, fresh

    def deposit(self, obs, route, support):
        arm = route.arm
        pick, place, top, grip = route.pick, route.place, route.top, route.clamp
        if not level(route):
            raise Blocked("Placement tilt out of range")
        self.mark(
            "bind",
            source=route.source.dump(),
            side=arm.side,
            pick=vars(pick),
            place=vars(place),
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
        proof = witness(obs, arm, route.source, pick)
        self.mark("lift", **proof)
        if not proof["elevated"] or not proof["seen"]:
            raise Blocked("Lift unconfirmed")
        obs, fresh = yield from self.inspect(obs, arm, support, place, grip)
        dz = fresh.height - support.height
        dx = math.dist(fresh.xy, place.xy)
        self.mark("recheck", distance=dx, vertical_change=dz, measurement=fresh.dump())
        if abs(dz) > 0.026 or dx > 0.030:
            raise Blocked("Unstable landing reference")
        if dx > 0.004 or abs(dz) > 0.004:
            z = place.floor + dz
            if top < z + pick.offset + 0.022:
                raise Blocked("Insufficient transit clearance")
            place = vertical(
                arm, fresh.xy, fresh.yaw, z, top, pick.offset + 0.005, place=True
            )
            if place.tilt > 0.32:
                raise Blocked("Updated placement tilt out of range")
            self.mark("rebind", goal=vars(place))
        obs = yield from self.drive(
            obs, arm, "carry", place.at(arm, top), grip, dwell=2, rate=0.101
        )
        obs = yield from self.straight(obs, arm, "deposit", place, place.low, grip)
        obs = yield from self.drive(
            obs, arm, "release", place.at(arm, place.low), 1.0, dwell=4, close=True
        )
        obs = yield from self.straight(obs, arm, "withdraw", place, top, 1.0)
        obs = yield from self.drive(obs, arm, "reset", arm.home, 1.0, dwell=1)
        self.sample(obs)
        top_patch = remeasure(
            view(obs), replace(route.source, xy=place.xy), base=place.floor, limit=0.040
        )
        offset = math.dist(top_patch.xy, place.xy)
        self.mark("placement", measurement=top_patch.dump(), error=offset)
        if offset > min(route.source.width, support.width) * 0.46:
            raise Blocked("Placement has inadequate measured overlap")
        return obs, top_patch, place.floor + top_patch.height

    def run(self, obs):
        self.sample(obs)
        arms = [Arm.observe(side, obs["state"]) for side in SIDES]
        items = detect(view(obs))
        self.mark(
            "initial",
            surfaces={k: v.dump() for k, v in items.items()},
            mounts={
                arm.side: dict(base=arm.base, yaw=arm.yaw, home=arm.home)
                for arm in arms
            },
        )
        cmd = self.program(obs["vision"]["cam_head"]["color"], items)
        order = ordering(arms, cmd, items)
        self.mark("program", operation=cmd.operator, order=order)
        if cmd.operator == "H":
            yield from self.transfer(obs, plan(arms, items[order[0]]))
            self.mark("finish_hold")
            return
        support = items[order[0]]
        floor = TABLE + support.height
        for idx, key in enumerate(order[1:]):
            source = items[key] if idx == 0 else remeasure(view(obs), items[key])
            others = [items[k] for k in order[idx + 2 :]]
            route, via = choose(arms, source, support, floor, others)
            if via:
                self.mark(
                    "propose_handoff",
                    xy=list(via.expected.xy),
                    next_arm=via.proposed.arm.side,
                )
                obs = yield from self.transfer(obs, route)
                self.sample(obs)
                rgb = view(obs)
                source = remeasure(rgb, via.expected, limit=0.032)
                layer = floor - support.height
                support = remeasure(rgb, support, layer)
                floor = layer + support.height
                self.mark(
                    "handoff",
                    measurement=source.dump(),
                    support=support.dump(),
                    error=math.dist(source.xy, via.expected.xy),
                )
                route = plan([via.proposed.arm], source, support, floor)
            obs, support, floor = yield from self.deposit(obs, route, support)
        self.mark("finish_stack")
