"""Keep a pre-occlusion reference alongside the stream. Retain the same braking policy."""

from concurrent.futures import Future
from threading import Thread

from rua_midcourse.controller import Controller as Midcourse
from rua_surface.controller import frame
from . import readback


class Controller(Midcourse):
    def arrange(self, obs, arms):
        self.unobstructed = frame(obs).copy()
        return super().arrange(obs, arms)

    def interpret(self, *args):
        result = Future()

        def invoke():
            try:
                result.set_result(readback.decide(self.unobstructed, *args))
            except Exception as exc:
                result.set_exception(exc)

        Thread(target=invoke, name="sim-revise-grasp", daemon=True).start()
        return result
