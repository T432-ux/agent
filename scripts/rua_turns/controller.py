"""Use the measured action panel, a relabelled panel and a separate order check."""

from functools import partial

from rua_anchor.controller import Controller as Parent
from rua_options.menu import propose
from rua_surface.controller import frame
from .priority import review


class Controller(Parent):
    def __init__(self, *args, assign=propose, authorize=review, **kwargs):
        super().__init__(*args, assign=assign, authorize=authorize, **kwargs)

    def arrange(self, obs, arms):
        scorer = self.authorize
        self.authorize = partial(scorer, frame(obs))
        try:
            return super().arrange(obs, arms)
        finally:
            self.authorize = scorer
