"""Stop if a new support cannot be reconciled with its earlier geometry."""

from rua_dojo.arm import Blocked
from rua_vantage.controller import Controller as Recovery
from .shape import check


class Controller(Recovery):
    def run(self, obs):
        self.last_placement = ()
        yield from super().run(obs)

    def deposit(self, obs, route, support):
        obs, placed, floor = yield from super().deposit(obs, route, support)
        # Memory changes only after release and placement were witnessed.
        self.last_placement = (route.source.dump(), placed.dump())
        return obs, placed, floor

    def inspect(self, obs, arm, support, place, grip):
        obs, fresh = yield from super().inspect(obs, arm, support, place, grip)
        proof = check(support.dump(), fresh.dump(), self.last_placement)
        self.mark("same_support", measurement=fresh.dump(), proof=proof)
        if proof["reason"]:
            raise Blocked(proof["reason"])
        return obs, fresh
