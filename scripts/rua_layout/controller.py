"""Place into a measured vacancy, verify the board, and optionally confirm."""

from dataclasses import replace
from time import monotonic_ns

import numpy as np

from rua_dojo.arm import Arm, Blocked, SIDES
from rua_dojo.trajectory import plan
from rua_dojo_follow.relay import level
from rua_glide.route import aside
from rua_revision.checkpoint import profile
from rua_surface.controller import frame
from rua_survey.controller import Controller as Survey
from rua_tap.controller import APERTURE, CLEAR, HIGH, route as tap
from . import board, menu, schedule


def transfer(arms, piece, target):
    # The support is a flat location. Do not add the phantom height of
    # another piece, or apply a rotation intended for a different object.
    destination = replace(piece, xy=target.xy)
    leg = plan(arms, piece, destination, board.PLANE)
    arm = leg.arm
    start = leg.pick.at(arm, leg.top)
    end = leg.place.at(arm, leg.top)
    if not level(leg):
        raise Blocked("Transfer requires excessive tilt")
    for a, b in ((aside(arm), start), (start, end), (end, aside(arm))):
        if min(arm.clearance(q, 0.044) for q in np.linspace(a, b, 23)) < 0.058:
            raise Blocked("Uncertain clearance between placements")
    return leg


def confirmation(arms, cap):
    arm, start = tap(arms, cap)
    if min(arm.clearance(q, 0.044) for q in np.linspace(aside(arm), start, 23)) < 0.058:
        raise Blocked("No clear approach to control")
    return arm, start


class Controller(Survey):
    def __init__(
        self,
        *args,
        select=menu.choose,
        assign=menu.propose,
        authorize=menu.review,
        **kwargs,
    ):
        super().__init__(*args, select=select, **kwargs)
        self.assign = assign
        self.authorize = authorize

    def arrange(self, obs, arms):
        model = profile(self.release)
        rgb = frame(obs)
        seen = board.perceive(rgb)
        self.mark("board", **seen.dump())
        proposal = self.assign(rgb, seen, self.instruction, model)
        self.mark("decision", response=proposal)
        try:
            goal = schedule.parse(
                proposal["text"], seen.state, len(seen.pads), seen.switches
            )
            path = schedule.route(seen.state, goal.positions, seen.centres())
        except ValueError as exc:
            raise Blocked(str(exc)) from exc
        confirmation_reply = self.authorize(seen, goal, self.instruction, model)
        self.mark("approval", response=confirmation_reply)
        if confirmation_reply["text"] != "Y":
            raise Blocked("Assignment was not authorized")
        cap = seen.switches.get(goal.signal)
        if cap:
            confirmation(arms, cap)
        # Preflight every transfer, but regenerate it with the latest
        # estimated positions and orientation before actually moving.
        pieces = list(seen.pieces)
        for move in path:
            target = seen.pads[move.destination]
            transfer(arms, pieces[move.item], target)
            pieces[move.item] = replace(pieces[move.item], xy=target.xy)
        self.mark(
            "assignment",
            goals=goal.positions,
            signal=goal.signal,
            moves=[vars(m) for m in path],
        )
        return seen, goal, path

    def check_occupancy(self, obs, seen, expected, stage, turn):
        self.sample(obs)
        start = monotonic_ns()
        pieces = board.verify(frame(obs), seen, expected)
        self.mark(
            "occupancy",
            turn=turn,
            stage=stage,
            locations=expected,
            observed=[p.dump() for p in pieces],
            elapsed_ms=(monotonic_ns() - start) / 1e6,
        )
        return pieces

    def acknowledge(self, obs, arms, seen, key, turn):
        cap = board.button(frame(obs), seen.switches[key])
        arm, start = confirmation(arms, cap)
        self.mark("acknowledge", turn=turn, key=key, cap=cap.dump(), side=arm.side)
        obs = yield from self.drive(obs, arm, "above_button", start, APERTURE, dwell=2)
        obs = yield from self.vertical(obs, arm, cap, "over_button", CLEAR)
        obs, _ = yield from self.stroke(obs, arm, cap, key, turn)
        obs = yield from self.vertical(obs, arm, cap, "clear_button", HIGH)
        obs = yield from self.drive(obs, arm, "leave_button", aside(arm), 1.0, dwell=3)
        self.sample(obs)
        now = board.button(frame(obs), cap)
        self.mark("button_returned", turn=turn, key=key, cap=now.dump())
        return obs

    def execute(self, obs):
        arms = [Arm.observe(k, obs["state"]) for k in SIDES]
        self.mark(
            "survey",
            mounts={a.side: dict(home=a.home, base=a.base, yaw=a.yaw) for a in arms},
        )
        for arm in arms:
            obs = yield from self.drive(obs, arm, "park", aside(arm), 1.0, dwell=2)
        self.sample(obs)
        try:
            seen, goal, path = self.arrange(obs, arms)
        except Blocked:
            yield from self.home(obs, arms)
            raise
        at = seen.state
        pieces = seen.pieces
        for i, m in enumerate(path):
            after = m.apply(at)
            leg = transfer(arms, pieces[m.item], seen.pads[m.destination])
            self.mark("transfer", turn=i, locations=at, **vars(m))
            obs, _ = yield from self.relocate(obs, leg)
            pieces = self.check_occupancy(obs, seen, after, "placed", i)
            if goal.signal != "-":
                obs = yield from self.acknowledge(obs, arms, seen, goal.signal, i)
                pieces = self.check_occupancy(obs, seen, after, "confirmed", i)
            at = after
        if at != goal.positions:
            raise Blocked("Incomplete assignment")
        self.mark("arranged", goals=at)
        yield from self.home(obs, arms)
        self.mark("finish_layout")

    def run(self, obs):
        self.sample(obs)
        menu_call = self.open_menu
        reply = menu_call(frame(obs), self.instruction, profile(self.release))
        if reply["text"] == "G":
            self.choice = "G"
            self.mark("select", response=reply)
            yield from self.execute(obs)
            return
        # Pass the single original decision through the inherited dispatch.
        # No second model request can silently change that decision.
        self.open_menu = lambda *args: reply
        try:
            yield from super().run(obs)
        finally:
            self.open_menu = menu_call
