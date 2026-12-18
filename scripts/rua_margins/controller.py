"""Use both visible ends of a held object and plan for a level upper layer."""

import math
from time import monotonic_ns
from rua_survey import stereo

from rua_dojo.arm import Arm, Blocked, SIDES, TABLE
from rua_dojo.trajectory import plan
from rua_dojo_follow.relay import choose
from rua_forms.controller import all_candidates
from rua_forms.ridge import read
from rua_glide.route import aside
from rua_revision.checkpoint import profile
from rua_sense.controller import Controller as Sense
from rua_surface.controller import frame
from rua_surface.menu import checked
from rua_surface.tracking import fresh

from . import detail, sections
from .profile import observe
from .layout import proposals, choose_support


class Controller(Sense):
    def __init__(self, *args, inspect_tiles=detail.choose, **kwargs):
        super().__init__(*args, **kwargs)
        self.inspect_tiles = inspect_tiles
        self.ends = None

    def measure_pair(self, obs, target, view):
        if self.body is not None:
            return (yield from super().measure_pair(obs, target, view))
        arm = view.arm
        frames = []
        for mark, q in zip(("scan_left", "scan_right"), view.joints, strict=True):
            obs = yield from self.drive(obs, arm, mark, q, 1.0, dwell=3)
            self.sample(obs)
            frames.append(obs)
        t0 = monotonic_ns()
        cloud = stereo.survey(*frames, arm.side, view.target)
        self.mark("stereo", elapsed_ms=(monotonic_ns() - t0) / 1e6, **cloud.stats())
        t0 = monotonic_ns()
        move, info, count = sections.choose(
            cloud, target, arm, arm.measured(obs["state"])[0]
        )
        self.mark(
            "pinch",
            elapsed_ms=(monotonic_ns() - t0) / 1e6,
            side=arm.side,
            observations=info,
            candidates=count,
            piece=vars(move.pose),
            pick=vars(move.approach),
            high=move.high,
            opened=move.opened,
            closed=move.closed,
        )
        return obs, move

    def program(self, rgb, items):
        try:
            return super().program(rgb, items)
        except Blocked as problem:
            if (
                self.choice != "S"
                or str(problem)
                not in (
                    "No unique unordered cardinality",
                    "Set membership was not confirmed",
                )
                or not 2 <= len(items) <= 6
            ):
                raise
        reply = self.inspect_tiles(rgb, items, self.instruction, profile(self.release))
        self.mark("tiles", response=reply)
        cmd = checked(reply["text"], items, self.instruction, self.choice)
        selected = {k: items[k] for k in cmd.refs}
        confirmed = all_candidates(selected, self.instruction)
        if cmd != confirmed:
            raise Blocked("Inconsistent localized selection")
        return cmd

    def inspect_surface(self, obs, stage):
        # A second estimate is required at every phase. Keep the original
        # aperture limit. Measure relative to initial closure, not the last
        # frame, so a sequence of small slips cannot accumulate unnoticed.
        self.sample(obs)
        leg = self.textured
        independent, error = read(obs, leg)
        if stage == "closed":
            self.ends = None
            self.near_view = obs
        result, status = observe(obs, leg, self.ends)
        if not math.isfinite(error) or abs(error) > 0.15:
            status = "aperture"
        if stage == "closed" and status == "steady":
            test, absent = observe(self.high_view, leg, result)
            self.mark(
                "negative",
                status=absent,
                edges=[vars(v) for v in test] if test else None,
            )
            if absent == "steady":
                status = "ambiguous"
        self.mark(
            "ridge",
            stage=stage,
            side=leg.arm.side,
            edge=vars(independent) if independent else None,
            opposite=[vars(v) for v in result] if result else None,
            error=error,
            status=status,
        )
        if status != "steady":
            raise Blocked("Unverified opposing boundaries")
        if stage == "closed":
            self.ends = result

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
            items = proposals(
                rgb,
                lambda: self.ground(rgb, self.instruction, profile(self.release)),
                self.mark,
            )
            self.mark("initial", surfaces={k: v.dump() for k, v in items.items()})
            cmd = self.program(frame(obs), items)
            order = choose_support(arms, cmd, items)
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
