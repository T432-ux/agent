"""Apply a second veto only after the original visual and shape checks."""

from rua_identity.controller import Controller as Identity
from rua_dojo.arm import Blocked
from .check import screen


class Controller(Identity):
    def inspect(self, obs, arm, support, place, grip):
        obs, fresh = yield from super().inspect(obs, arm, support, place, grip)
        proof = screen(support.dump(), fresh.dump(), self.last_placement)
        self.mark("dimension_check", proof=proof)
        if proof["reason"]:
            raise Blocked(proof["reason"])
        return obs, fresh
