"""A single geometric recovery after a tilt or visibility refusal in simulation."""

import math

from rua_dojo.arm import Arm, Blocked, SIDES, TABLE
from rua_dojo.trajectory import plan, witness
from rua_dojo_follow.agent import Controller as Feedback, ordering, unreliable, view
from rua_dojo_follow.photometry import detect, remeasure
from rua_dojo_follow.relay import choose
from rua_parallax.grip import evidence, confirms
from .reach import lower_transit
from .visibility import clearance, expose, path_clear

VISIBILITY = frozenset(
    {
        "Landing surface occluded",
        "No unique current match",
        "Second view does not establish the landing surface",
    }
)


class Controller(Feedback):
    """Keep ordinary paths, the original menu, and the task completion rule."""

    def step(self, obs):
        self.observation = obs
        try:
            return super().step(obs)
        finally:
            self.observation = None

    def deposit(self, obs, route, support):
        self.carrying = route
        try:
            return (yield from super().deposit(obs, route, support))
        finally:
            self.carrying = None

    def inspect(self, obs, arm, support, place, grip):
        try:
            return (yield from super().inspect(obs, arm, support, place, grip))
        except Blocked as exc:
            if str(exc) not in VISIBILITY:
                raise
            reason = str(exc)
        # The parent may have moved since the original exposure. Never use
        # that image or joint state as the starting point for the second look.
        obs = self.observation
        self.sample(obs)
        current, _ = arm.measured(obs["state"])
        route = self.carrying
        self.mark(
            "visibility_refusal",
            reason=reason,
            support=support.dump(),
            floor=place.floor,
            side=arm.side,
        )
        result = expose(arm, current, support, place.floor)
        self.mark(
            "reveal_patch",
            margin=result.gap,
            travel=result.travel,
            goal=result.joints,
            height=result.height,
            initial=clearance(arm, current, support, place.floor),
        )
        obs = yield from self.drive(
            obs, arm, "expose", result.joints, grip, dwell=2, rate=0.075
        )
        self.sample(obs)
        actual, _ = arm.measured(obs["state"])
        gap = clearance(arm, actual, support, place.floor)
        if gap < 0.004:
            raise Blocked("Measured arm still crosses the patch")
        wrist = obs["vision"]["cam_" + arm.side + "_wrist"]["color"]
        proof = evidence(wrist, obs["state"], arm.side, route.source, route.pick)
        lift = witness(obs, arm, route.source, route.pick)
        self.mark("keep_grip", margin=gap, evidence=proof, lift=lift)
        if not (confirms(proof) and lift["seen"] and lift["elevated"]):
            raise Blocked("Grasp not corroborated after revealing support")
        fresh = remeasure(view(obs), support, place.floor - support.height)
        self.mark("patch_observation", measurement=fresh.dump())
        if unreliable(support, fresh):
            raise Blocked("Support remains uncertain in the additional view")
        if not path_clear(arm, actual, place.at(arm, route.top), place.floor):
            raise Blocked("No raised path after exposing support")
        return obs, fresh

    def run(self, obs):
        # Identical identification, assembly order and normal handoff. The
        # locked parent inlines its route choices, so dispatch them here.
        self.sample(obs)
        arms = [Arm.observe(side, obs["state"]) for side in SIDES]
        items = detect(view(obs))
        self.mark(
            "initial",
            surfaces={k: v.dump() for k, v in items.items()},
            mounts={a.side: dict(base=a.base, yaw=a.yaw, home=a.home) for a in arms},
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
            try:
                route, via = choose(arms, source, support, floor, others)
            except Blocked as exc:
                if str(exc) != "No sufficiently level placement":
                    raise
                self.mark(
                    "tilt_refusal",
                    reason=str(exc),
                    source=source.dump(),
                    support=support.dump(),
                    floor=floor,
                )
                route, previous = lower_transit(arms, source, support, floor)
                via = None
                self.mark(
                    "transit",
                    side=route.arm.side,
                    old_top=previous.top,
                    old_pick=previous.pick.tilt,
                    old_place=previous.place.tilt,
                    top=route.top,
                    pick=route.pick.tilt,
                    place=route.place.tilt,
                )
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
