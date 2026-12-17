"""Use only the controls still available under the operator's stated prohibition."""

from rua_dojo.arm import Blocked
from rua_turns.controller import Controller as Parent
from . import panel
from .permission import restriction


class Controller(Parent):
    def __init__(
        self,
        *args,
        select=panel.select,
        assign=panel.propose,
        authorize=panel.review,
        **kwargs,
    ):
        super().__init__(
            *args, select=select, assign=assign, authorize=authorize, **kwargs
        )

    def arrange(self, obs, arms):
        board, plan = super().arrange(obs, arms)
        if restriction(self.instruction) != "unchanged" and plan.confirmations:
            raise Blocked("Confirmation not permitted")
        return board, plan

    def acknowledge(self, *args, **kwargs):
        if restriction(self.instruction) != "unchanged":
            raise Blocked("Confirmation not permitted")
        return (yield from super().acknowledge(*args, **kwargs))
