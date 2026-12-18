"""Simulated amendments at the first stable lift. No reset of the held object."""

from concurrent.futures import Future
from dataclasses import replace
from math import dist
from threading import Thread

import cv2
import numpy as np

from rua_dojo.arm import Blocked, SIDES, controls
from rua_glide.route import aside
from rua_layout.controller import confirmation, transfer
from rua_live.watch import thumbnail
from rua_revision.checkpoint import profile
from rua_sense.controller import Controller as Sense
from rua_surface.controller import frame
from . import readback


class Controller(Sense):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.air_tick = None
        self.previous_words = None
        self.closed_view = None

    def sample(self, obs):
        if self.t not in self.snapshots:
            with (self.folder / f"rgb-{self.t:04d}.npz").open("xb") as out:
                np.savez(out, **{k: v["color"] for k, v in obs["vision"].items()})
            self.snapshots.add(self.t)

    def signal(self):
        # An outbound notification for scheduling. No reply, test or timing
        # metadata enters the agent. The amendment itself arrives as text.
        (self.folder / "held").touch(exist_ok=False)

    def inspect_grip(self, obs, stage, before=None):
        grip, status = super().inspect_grip(obs, stage, before)
        if stage == "closed":
            side = self.active_leg.arm.side
            self.closed_view = obs["vision"]["cam_" + side + "_wrist"]["color"].copy()
        return grip, status

    def airborne(self, obs, stage, before):
        obs, grip = yield from super().airborne(obs, stage, before)
        if (
            stage == "raised"
            and self.turn == 0
            and self.previous_words is None
            and self.air_tick is None
        ):
            self.air_tick = self.t
            self.mark("first_lift", side=self.active_leg.arm.side)
            self.signal()
        return obs, grip

    def step(self, obs):
        # A single correction can take over only immediately after the grip
        # check. The caller must have rejected the unpublished carry command.
        if (
            self.stream is not None
            and self.instruction != obs["instruction"]
            and self.air_tick == self.t - 1
            and self.phase == "carry"
            and self.previous_words is None
            and self.active_leg is not None
        ):
            route = self.active_leg
            self.previous_words = self.instruction
            self.stream.close()
            self.stream = None
            self.active_leg = route
        return super().step(obs)

    def run(self, obs):
        if self.previous_words is None:
            return (yield from super().run(obs))
        return (yield from self.amend(obs))

    def interpret(self, *args):
        answer = Future()

        def invoke():
            try:
                answer.set_result(readback.decide(*args))
            except Exception as exc:
                answer.set_exception(exc)

        Thread(target=invoke, name="sim-interpret-change", daemon=True).start()
        return answer

    def available(self, answer):
        return answer.done()

    def stable(self, obs, before, baseline):
        now = obs["state"]
        deviation = max(
            float(np.max(np.abs(np.subtract(now[k], before[k]))))
            for k in (s + "_arm_joint_state" for s in SIDES)
        )
        shift = max(
            dist(now[s + "_ee_pose"][:3], before[s + "_ee_pose"][:3]) for s in SIDES
        )
        mask = cv2.absdiff(thumbnail(frame(obs)), baseline).max(2) > 38
        peak = float(
            cv2.boxFilter(mask.astype(np.float32), -1, (12, 12), normalize=True).max()
        )
        _, grip = self.inspect_grip(obs, "braking", self.carried)
        self.mark(
            "hover", joint=deviation, shift=shift, pixels=float(mask.mean()), peak=peak
        )
        if (
            deviation >= 0.018
            or shift >= 0.005
            or mask.mean() >= 0.015
            or peak >= 0.16
            or grip != "steady"
        ):
            raise Blocked("Unstable grasp or scene during amendment")

    def listen_held(self, obs):
        leg = self.active_leg
        side = leg.arm.side
        state = obs["state"]
        q, point = leg.arm.measured(state)
        if (
            dist(point, (*leg.pick.xy, leg.top)) > 0.006
            or leg.top - leg.pick.low < 0.047
            or self.turn != 0
            or self.closed_view is None
        ):
            raise Blocked("Not above confirmed source")
        self.sample(obs)
        thumb = thumbnail(frame(obs))
        wrist = obs["vision"]["cam_" + side + "_wrist"]["color"]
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
                if update is None:
                    raise Blocked("Unresolved mid-transfer correction")
                return obs, update, state, thumb
            obs = yield controls(obs["state"], side, q, leg.clamp)
        raise Blocked("No timely agreement while holding")

    def land(self, obs, put_back):
        leg = self.active_leg
        arm, grip = leg.arm, leg.clamp
        if put_back:
            # Re-use the measured source and retract vertically. Do not move
            # horizontally towards a now unauthorized target.
            place = replace(leg.pick, offset=leg.pick.offset + 0.003)
        else:
            place = leg.place
            obs = yield from self.drive(
                obs, arm, "carry", place.at(arm, leg.top), grip, dwell=2, rate=0.101
            )
        self.mark("new_landing", restore=put_back, goal=vars(place))
        obs = yield from self.straight(obs, arm, "deposit", place, place.low, grip)
        obs = yield from self.drive(
            obs, arm, "release", place.at(arm, place.low), 1.0, dwell=4, close=True
        )
        obs = yield from self.straight(obs, arm, "withdraw", place, leg.top, 1.0)
        obs = yield from self.drive(obs, arm, "clear", aside(arm), 1.0, dwell=2)
        self.active_leg = None
        return obs

    def amend(self, obs):
        obs, update, initial, thumb = yield from self.listen_held(obs)
        scope, press = update["scope"], update["press"]
        arms, seen, original = self.survey_arms, self.reference, self.program
        if scope == "hold":
            leg = self.active_leg
            q = leg.arm.measured(initial)[0]
            for _ in range(4):
                obs = yield controls(obs["state"], leg.arm.side, q, leg.clamp)
                self.stable(obs, initial, thumb)
            self.mark("holding_still")
            return
        first = original.moves[0]
        if (
            first.source != self.occupied[first.item]
            or first.destination in self.occupied
        ):
            raise Blocked("Source or empty site changed")
        if scope == "exchange":
            if len(seen.state) != 2 or original.positions != tuple(
                reversed(seen.state)
            ):
                raise Blocked("Original transfer sequence is not an exchange")
        if press:
            if len(seen.switches) != 1:
                raise Blocked("Ambiguous new control")
            (key,) = seen.switches
            confirmation(arms, seen.switches[key])
        restored = scope == "return"
        obs = yield from self.land(obs, restored)
        if not restored:
            self.occupied = first.apply(self.occupied)
            self.turn = 1
        obs, pieces = yield from self.reobserve(obs, seen, self.occupied, "revised", 0)
        if scope == "exchange":
            for i, move in enumerate(original.moves[1:], 1):
                leg = transfer(arms, pieces[move.item], seen.pads[move.destination])
                self.mark("transfer", turn=i, locations=self.occupied, **vars(move))
                obs, _ = yield from self.relocate(obs, leg)
                obs, pieces = yield from self.reobserve(
                    obs, seen, self.occupied, "revised", i
                )
            if self.occupied != original.positions:
                raise Blocked("Incomplete revised exchange")
        if press:
            obs = yield from self.acknowledge(obs, arms, seen, key, self.turn - 1)
            obs, _ = yield from self.reobserve(
                obs, seen, self.occupied, "confirmed", self.turn - 1
            )
        yield from self.home(obs, arms)
        self.mark("revised_finish", scope=scope, tap=press, locations=self.occupied)
