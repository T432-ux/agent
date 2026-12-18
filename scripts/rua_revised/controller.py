"""Keep receiving frames and recheck the wrist throughout interpretation."""

from concurrent.futures import Future
from threading import Thread

from rua_dojo.arm import Blocked
from rua_midcourse.controller import Controller as Midcourse
from . import readback

from .sameness import consistency


class Controller(Midcourse):
    def interpret(self, head, closed, current, words, model):
        # The overview is monitored throughout by stable(). It never enters
        # the camera-relative comparison of the two wrist images.
        pending = Future()

        def invoke():
            try:
                pending.set_result(readback.decide(closed, current, words, model))
            except Exception as exc:
                pending.set_exception(exc)

        Thread(target=invoke, name="sim-read-amendment", daemon=True).start()
        return pending

    def stable(self, obs, before, baseline):
        super().stable(obs, before, baseline)
        side = self.active_leg.arm.side
        current = obs["vision"]["cam_" + side + "_wrist"]["color"]
        check = consistency(self.closed_view, current)
        self.mark("appearance", **check)
        if not check["stable"]:
            raise Blocked("Wrist appearance changed while holding")
