"""Recheck uncertain observations without issuing another manipulation command."""

from dataclasses import replace
from time import monotonic_ns

import numpy as np

from rua_compose.controller import Controller as Parent
from rua_dojo.arm import Arm, Blocked, SIDES, controls
from rua_glide.route import aside
from rua_layout import board
from rua_layout.controller import confirmation, transfer
from rua_revision.checkpoint import profile
from rua_surface.controller import frame
from . import menu
from .binding import decode, reconcile


def hold(state):
    return controls(
        state,
        "left",
        np.asarray(state["left_arm_joint_state"]),
        state["left_ee_joint_state"][0],
    )


class Controller(Parent):
    def __init__(
        self,
        *args,
        select=menu.choose,
        assign=menu.propose,
        authorize=menu.review,
        **kwargs,
    ):
        super().__init__(
            *args, select=select, assign=assign, authorize=authorize, **kwargs
        )

    def arrange(self, obs, arms):
        model = profile(self.release)
        rgb = frame(obs)
        seen = board.perceive(rgb)
        self.mark("board", **seen.dump())
        proposal = self.assign(rgb, seen, self.instruction, model)
        self.mark("decision", response=proposal)
        try:
            first = decode(seen, proposal["text"])
        except ValueError as exc:
            raise Blocked(str(exc)) from exc
        reply = self.authorize(seen, first, self.instruction, model)
        self.mark("approval", response=reply)
        plan, why = reconcile(seen, first, reply["readback"])
        if reply["text"] != "Y" or why:
            raise Blocked("Assignment was not authorized")
        if plan.confirmations:
            confirmation(arms, seen.switches[plan.signal])
        pieces = list(seen.pieces)
        for move in plan.moves:
            target = seen.pads[move.destination]
            transfer(arms, pieces[move.item], target)
            pieces[move.item] = replace(pieces[move.item], xy=target.xy)
        self.mark("assignment", **plan.receipt())
        return seen, plan

    def reobserve(self, obs, seen, expected, stage, turn):
        # A missing contour is a loss of visibility, not evidence that an
        # object moved. On a real contradiction we stop immediately.
        consecutive = 0
        for attempt in range(5):
            self.sample(obs)
            start = monotonic_ns()
            try:
                pieces = board.verify(frame(obs), seen, expected)
            except Blocked as exc:
                if str(exc) != "Cannot reidentify a physical pad":
                    raise
                consecutive = 0
            else:
                consecutive += 1
                if attempt == 0 or consecutive >= 2:
                    self.mark(
                        "occupancy",
                        turn=turn,
                        stage=stage,
                        locations=expected,
                        observed=[p.dump() for p in pieces],
                        elapsed_ms=(monotonic_ns() - start) / 1e6,
                        extra=attempt,
                    )
                    return obs, pieces
            if attempt < 4:
                self.mark(
                    "reobserve",
                    turn=turn,
                    stage=stage,
                    attempt=attempt,
                    matched=consecutive,
                )
                self.phase = "reobserve"
                obs = yield hold(obs["state"])
        raise Blocked("No stable pad identification after waiting")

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
            seen, plan = self.arrange(obs, arms)
        except Blocked:
            yield from self.home(obs, arms)
            raise
        at, pieces = seen.state, seen.pieces
        confirmed = []
        for i, move in enumerate(plan.moves):
            after = move.apply(at)
            leg = transfer(arms, pieces[move.item], seen.pads[move.destination])
            self.mark("transfer", turn=i, locations=at, **vars(move))
            obs, _ = yield from self.relocate(obs, leg)
            obs, pieces = yield from self.reobserve(obs, seen, after, "placed", i)
            if i in plan.confirmations:
                obs = yield from self.acknowledge(obs, arms, seen, plan.signal, i)
                obs, pieces = yield from self.reobserve(
                    obs, seen, after, "confirmed", i
                )
                confirmed.append(i)
            at = after
        if at != plan.positions or tuple(confirmed) != plan.confirmations:
            raise Blocked("Unfinished obligations")
        self.mark("arranged", goals=at, confirmations=confirmed)
        yield from self.home(obs, arms)
        self.mark("finish_layout")
