"""Single intervention during a simulated transfer. Re-plan from the observed pose."""

from concurrent.futures import Future
from hashlib import sha256
from math import dist
from threading import Thread

import numpy as np
from rua_dojo.arm import Blocked, controls
from rua_guarded.controller import Controller as Guarded
from rua_live.watch import thumbnail
from rua_revised.controller import Controller as Revised
from rua_revision.checkpoint import profile
from rua_surface.controller import frame

from . import readback


def progress(point, leg):
    delta = np.subtract(leg.place.xy, leg.pick.xy)
    step = np.subtract(point[:2], leg.pick.xy)
    if not np.isfinite(point).all() or not float(delta @ delta) >= 0.065**2:
        raise Blocked("No measured in-air path")
    fraction = float((step @ delta) / (delta @ delta))
    return fraction, float(np.linalg.norm(step))


def route_margin(arm, current, goal):
    gap = min(float(arm.clearance(q, 0.044)) for q in np.linspace(current, goal, 23))
    if not np.isfinite(gap) or gap < 0.058:
        raise Blocked("Insufficient clearance on amended route")
    return gap


def new_camera_pair(held, head, wrist):
    pair = [sha256(rgb.tobytes()).hexdigest() for rgb in (head, wrist)]
    if any(x in observed for x, observed in zip(pair, held, strict=True)):
        raise Blocked("Repeated RGB during amended carry")
    for value, observed in zip(pair, held, strict=True):
        observed.add(value)


class Controller(Revised):
    def airborne(self, obs, stage, before):
        # Preserve the original grip checks. No event at the top of the lift.
        return (yield from Guarded.airborne(self, obs, stage, before))

    def drive(self, obs, arm, phase, target, grip, **kwargs):
        run = super().drive(obs, arm, phase, target, grip, **kwargs)
        if (
            phase != "carry"
            or self.choice != "G"
            or self.turn != 0
            or self.previous_words is not None
            or self.active_leg is None
        ):
            return (yield from run)
        leg = self.active_leg
        incoming = None
        try:
            while True:
                try:
                    command = run.send(incoming)
                except StopIteration as done:
                    if self.air_tick is None:
                        raise Blocked("No observed mid-route interval")
                    return done.value
                if self.phase == "carry" and self.air_tick is None:
                    _, point = arm.measured(obs["state"])
                    fraction, moved = progress(point, leg)
                    if 0.34 <= fraction <= 0.70 and moved >= 0.030:
                        self.air_tick = self.t
                        self.inflight = point.copy()
                        self.mark(
                            "in_transit",
                            side=arm.side,
                            progress=fraction,
                            distance=moved,
                            point=point.tolist(),
                        )
                        self.signal()
                obs = incoming = yield command
        finally:
            run.close()

    def interpret(self, head, closed, current, words, model):
        result = Future()

        def invoke():
            try:
                result.set_result(readback.decide(closed, current, words, model))
            except Exception as exc:
                result.set_exception(exc)

        Thread(target=invoke, name="sim-amend-carry", daemon=True).start()
        return result

    def stable(self, obs, before, baseline):
        super().stable(obs, before, baseline)
        side = self.active_leg.arm.side
        wrist = obs["vision"]["cam_" + side + "_wrist"]["color"]
        new_camera_pair(self.received, frame(obs), wrist)
        self.mark("fresh_pair", side=side, count=len(self.received[0]))

    def listen_held(self, obs):
        leg = self.active_leg
        state = obs["state"]
        q, point = leg.arm.measured(state)
        side = leg.arm.side
        fraction, moved = progress(point, leg)
        if (
            dist(point, self.inflight) > 0.005
            or not 0.34 <= fraction <= 0.70
            or moved < 0.030
            or point[2] - leg.pick.low < 0.047
            or self.turn != 0
            or self.closed_view is None
            or leg.arm.clearance(q, 0.044) < 0.058
        ):
            raise Blocked("Missing safe in-transit pose")
        self.sample(obs)
        thumb = thumbnail(frame(obs))
        wrist = obs["vision"]["cam_" + side + "_wrist"]["color"]
        self.received = (set(), set())
        self.mark("brake", side=side, clamp=leg.clamp, requested=self.instruction)
        self.phase = "hover"
        pending = self.interpret(
            frame(obs).copy(),
            self.closed_view,
            wrist.copy(),
            self.instruction,
            profile(self.release),
        )
        for _ in range(45):
            self.stable(obs, state, thumb)
            if self.available(pending):
                update, receipt = pending.result()
                self.mark("amendment", receipt=receipt, change=update)
                if update is None or len(self.received[0]) < 2:
                    raise Blocked("Unresolved mid-transfer correction")
                return obs, update, state, thumb
            obs = yield controls(obs["state"], side, q, leg.clamp)
        raise Blocked("No timely agreement in transit")

    def land(self, obs, put_back):
        leg = self.active_leg
        arm = leg.arm
        goal = leg.pick if put_back else leg.place
        q, _ = arm.measured(obs["state"])
        target = goal.at(arm, leg.top)
        gap = route_margin(arm, q, target)
        self.mark("route_check", reverse=put_back, clearance=gap, destination=goal.xy)
        if put_back:
            # Retrace the upper path before allowing any descent to the original pad.
            obs = yield from self.drive(
                obs, arm, "reverse", target, leg.clamp, dwell=2, rate=0.075
            )
            _, point = arm.measured(obs["state"])
            if dist(point, (*leg.pick.xy, leg.top)) > 0.006:
                raise Blocked("Return did not reach the original high pose")
        return (yield from super().land(obs, put_back))
