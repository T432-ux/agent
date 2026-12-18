"""Combine an observable instruction contract with a bounded pre-lift recovery."""

from dataclasses import replace
from math import dist
from time import monotonic_ns

from rua_anchor.controller import hold
from rua_button_veto.controller import Controller as Parent
from rua_button_veto.permission import restriction
from rua_dojo.arm import Blocked
from rua_glide.route import aside
from rua_inhand import monitor
from rua_layout import board
from rua_layout.controller import confirmation, transfer
from rua_pact import planner
from rua_reentry.controller import survey_target
from rua_revision.checkpoint import profile
from rua_surface.controller import frame


class RetryAtSource(Exception):
    """Can only originate before the first upward command of this grasp."""

    def __init__(self, obs):
        super().__init__("Uncertain grasp before lift")
        self.obs = obs


def other_arm(arms, original, piece, pad, *, solve=transfer):
    # Recompute, including approach and withdrawal clearance. Never silently
    # reuse a failed contact or alter the requested destination.
    others = [a for a in arms if a.side != original.arm.side]
    if len(others) != 1:
        raise Blocked("No independent second reach")
    retry = solve(others, piece, pad)
    if (
        retry.arm is not others[0]
        or retry.place is None
        or retry.pick.tilt > original.pick.tilt
        or retry.place.floor != original.place.floor
        or retry.place.xy != original.place.xy
        or retry.place.tilt > max(original.pick.tilt, original.place.tilt)
    ):
        raise Blocked("Alternative grasp would change the task or increase tilt")
    return retry


class Controller(Parent):
    def __init__(self, *args, read_request=planner.decide, revoked=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.read_request = read_request
        self.revoked = revoked or (self.folder.parent / "review.revoked").exists
        self.active_leg = None

    def run(self, obs):
        if planner.veto(self.instruction):
            self.mark("veto")
            raise Blocked("Cancelled, contradictory or unsupported request")
        yield from super().run(obs)

    def arrange(self, obs, arms):
        rgb = frame(obs)
        seen = board.perceive(rgb)
        self.mark("board", **seen.dump())
        plan, replies = self.read_request(
            rgb, seen, self.instruction, profile(self.release), revoked=self.revoked
        )
        self.mark("readings", responses=replies)
        if self.revoked():
            self.mark("review_revoked")
            raise Blocked("Obsolete proposal")
        if plan is None:
            raise Blocked("No consistent interpretation")
        if plan.confirmations:
            if restriction(self.instruction) != "unchanged":
                raise Blocked("Confirmation not permitted")
            confirmation(arms, seen.switches[plan.signal])
        pieces = list(seen.pieces)
        for move in plan.moves:
            dest = seen.pads[move.destination]
            transfer(arms, pieces[move.item], dest)
            pieces[move.item] = replace(pieces[move.item], xy=dest.xy)
        self.mark("assignment", **plan.receipt())
        self.survey_arms, self.reference = tuple(arms), seen
        self.program, self.occupied, self.turn = plan, seen.state, 0
        return seen, plan

    def inspect_grip(self, obs, stage, before=None):
        self.sample(obs)
        started = monotonic_ns()
        route = self.active_leg
        side = route.arm.side
        grip = monitor.read(
            obs["vision"]["cam_" + side + "_wrist"]["color"],
            obs["state"],
            side,
            route.source,
            route.clamp,
        )
        if before is not None:
            status = monitor.compare(before, grip)
        elif grip.alert:
            status = "risk"
        elif grip.outline is None:
            status = "unknown"
        else:
            status = "steady"
        self.mark(
            "grip",
            stage=stage,
            side=side,
            turn=self.turn,
            status=status,
            reading=grip.dump(),
            elapsed_ms=(monotonic_ns() - started) / 1e6,
        )
        return grip, status

    def airborne(self, obs, stage, before):
        grip, status = self.inspect_grip(obs, stage, before)
        if status == "review":
            # An isolated silhouette change can be a background merge. Wait for
            # two steady views without an absolute warning or further change.
            for _ in range(2):
                self.phase = "check_grip"
                obs = yield hold(obs["state"])
                fresh, stable = self.inspect_grip(obs, "holding", grip)
                if stable != "steady" or monitor.compare(before, fresh) in (
                    "risk",
                    "unknown",
                ):
                    raise Blocked("Continued change in airborne grasp")
                grip = fresh
        elif status != "steady":
            raise Blocked("Unverified airborne grasp")
        return obs, grip

    def straight(self, obs, arm, phase, goal, z, grip, **kwargs):
        if self.active_leg is not None:
            if phase == "lift":
                self.closed, status = self.inspect_grip(obs, "closed")
                if status == "risk":
                    raise RetryAtSource(obs)
                if status != "steady":
                    raise Blocked("Cannot see closed grasp")
            elif phase == "deposit":
                obs, _ = yield from self.airborne(obs, "before_descent", self.carried)
        return (yield from super().straight(obs, arm, phase, goal, z, grip, **kwargs))

    def drive(self, obs, arm, phase, target, grip, **kwargs):
        if phase == "carry" and self.active_leg is not None:
            obs, self.carried = yield from self.airborne(obs, "raised", self.closed)
        return (
            yield from super().drive(
                obs, arm, phase, survey_target(arm, phase, target), grip, **kwargs
            )
        )

    def supported_reset(self, obs, route):
        arm, pick = route.arm, route.pick
        _, xyz = arm.measured(obs["state"])
        if dist(xyz, (*pick.xy, pick.low)) > 0.005:
            raise Blocked("Outside the low contact zone")
        self.mark("reset_grasp", turn=self.turn, side=arm.side, xyz=xyz.tolist())
        obs = yield from self.drive(
            obs, arm, "source_open", pick.at(arm, pick.low), 1.0, dwell=4, close=True
        )
        if float(obs["state"][arm.side + "_ee_joint_state"][0]) < 0.98:
            raise Blocked("Could not release on original support")
        obs = yield from self.straight(obs, arm, "reset_up", pick, route.top, 1.0)
        obs = yield from self.drive(obs, arm, "clear", aside(arm), 1.0, dwell=2)
        return (
            yield from self.reobserve(
                obs, self.reference, self.occupied, "source", self.turn
            )
        )

    def relocate(self, obs, route, support=None):
        if self.choice != "G" or support is not None or route.place is None:
            return (yield from super().relocate(obs, route, support))
        move = self.program.moves[self.turn]
        original = route
        for attempt in range(2):
            self.active_leg = route
            try:
                result = yield from super().relocate(obs, route)
            except RetryAtSource as issue:
                closed = issue.obs
            else:
                self.occupied = move.apply(self.occupied)
                self.turn += 1
                return result
            finally:
                self.active_leg = None
            obs, pieces = yield from self.supported_reset(closed, route)
            if attempt:
                raise Blocked("Second grasp also unstable")
            route = other_arm(
                self.survey_arms,
                original,
                pieces[move.item],
                self.reference.pads[move.destination],
            )
            self.mark(
                "retry_grasp",
                turn=self.turn,
                side=route.arm.side,
                source=route.source.dump(),
                previous=original.arm.side,
            )
        raise Blocked("Exhausted recovery budget")
