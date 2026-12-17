"""Execute only the authorized sequence, checking each intermediate state."""

from dataclasses import replace

from rua_dojo.arm import Arm, Blocked, SIDES
from rua_glide.route import aside
from rua_layout import board
from rua_layout.controller import transfer, confirmation
from rua_revision.checkpoint import profile
from rua_surface.controller import frame
from rua_uncover.controller import Controller as Parent
from . import menu
from .program import compile_plan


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
            plan = compile_plan(seen, proposal["text"])
        except ValueError as exc:
            raise Blocked(str(exc)) from exc
        reply = self.authorize(seen, plan, self.instruction, model)
        self.mark("approval", response=reply)
        if reply["text"] != "Y":
            raise Blocked("Assignment was not authorized")
        if plan.confirmations:
            confirmation(arms, seen.switches[plan.signal])
        # Reject infeasible plans before touching any object.
        pieces = list(seen.pieces)
        for move in plan.moves:
            target = seen.pads[move.destination]
            transfer(arms, pieces[move.item], target)
            pieces[move.item] = replace(pieces[move.item], xy=target.xy)
        self.mark("assignment", **plan.receipt())
        return seen, plan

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
        at = seen.state
        pieces = seen.pieces
        confirmed = []
        for i, move in enumerate(plan.moves):
            after = move.apply(at)
            leg = transfer(arms, pieces[move.item], seen.pads[move.destination])
            self.mark("transfer", turn=i, locations=at, **vars(move))
            obs, _ = yield from self.relocate(obs, leg)
            pieces = self.check_occupancy(obs, seen, after, "placed", i)
            if i in plan.confirmations:
                obs = yield from self.acknowledge(obs, arms, seen, plan.signal, i)
                pieces = self.check_occupancy(obs, seen, after, "confirmed", i)
                confirmed.append(i)
            at = after
        if at != plan.positions or tuple(confirmed) != plan.confirmations:
            raise Blocked("Unfinished obligations")
        self.mark("arranged", goals=at, confirmations=confirmed)
        yield from self.home(obs, arms)
        self.mark("finish_layout")
