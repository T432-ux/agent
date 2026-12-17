"""A flat push can include turning without closing the fingers on the object."""

import numpy as np

from rua_dojo.agent import Controller as Grasp
from rua_dojo.arm import Arm, Blocked, SIDES, TABLE, controls, stride
from rua_revision.checkpoint import profile
from rua_slide.geometry import Uncertain
from rua_glide.controller import Controller as Original
from rua_glide.route import HIGH, aside, error
from rua_steer.route import MAX_STEPS, LOW, target, plan, tail


class Controller(Original):
    def position(self, obs, arm, phase, xy, z, a, grip, *, roll=None):
        self.phase = phase
        stable = 0
        for _ in range(18):
            q, xyz = arm.measured(obs["state"])
            deviation = np.r_[xy, TABLE + z] - xyz
            stable = stable + 1 if np.linalg.norm(deviation) < 0.0025 else 0
            if stable >= 3:
                self.mark("at", xyz=xyz, side=arm.side, phase=phase)
                return obs
            pt = xyz + deviation / max(1.0, np.linalg.norm(deviation) / 0.012)
            pose = target(
                arm, pt[:2], pt[2] - TABLE, a, q[-1] if roll is None else roll
            )
            command = stride(q, pose, 0.084)
            if arm.clearance(command, 0.044) < 0.0007:
                raise Blocked("Loss of vertical clearance")
            obs = yield controls(obs["state"], arm.side, command, grip)
        raise Blocked("Unsettled at " + phase)

    def contact(self, obs, sweep):
        arm, points, g = sweep.arm, sweep.points, sweep.grip
        first, last = points[0], points[-1]
        high = target(arm, first[:2], HIGH, first[2], sweep.roll)
        obs = yield from self.drive(obs, arm, "above", high, g, dwell=2)
        obs = yield from self.position(obs, arm, "lower", first[:2], LOW, first[2], g)
        self.phase = "slide"
        for prev, nxt in zip(points, points[1:]):
            q, xyz = arm.measured(obs["state"])
            if (
                np.linalg.norm(xyz[:2] - prev[:2]) > 0.016
                or abs(xyz[2] - TABLE - LOW) > 0.008
            ):
                raise Blocked("Contact path lost tracking")
            goal = target(arm, nxt[:2], LOW, nxt[2], q[-1])
            command = stride(q, goal, 0.109)
            if arm.clearance(command, 0.044) < 0.0007:
                raise Blocked("Contact would cross table")
            obs = yield controls(obs["state"], arm.side, command, g)
        obs = yield from self.position(obs, arm, "settle", last[:2], LOW, last[2], g)
        off = tail(last[:2], last[2])
        obs = yield from self.position(obs, arm, "separate", off, LOW, last[2], g)
        obs = yield from self.position(obs, arm, "rise", off, HIGH, last[2], g)
        return (yield from self.drive(obs, arm, "reveal", aside(arm), g, dwell=3))

    def run(self, obs):
        self.sample(obs)
        decision = self.select(
            obs["vision"]["cam_head"]["color"], self.instruction, profile(self.release)
        )
        self.mark("select", response=decision)
        if decision["text"] == "G":
            yield from Grasp.run(self, obs)
            return
        if decision["text"] != "P":
            raise Blocked("No operation selected")
        arms = [Arm.observe(k, obs["state"]) for k in SIDES]
        self.mark("survey", bases=[a.base for a in arms])
        for arm in arms:
            obs = yield from self.drive(obs, arm, "park", aside(arm), 0.55, dwell=3)
        reference = None
        failure = "Contact limit"
        for j in range(8):
            try:
                frame = self.measure(obs, reference)
                if reference is None:
                    reference = frame
                if error(frame).close():
                    failure = None
                    break
                if j >= 7 or self.t > 469:
                    break
                sweep, meta = plan(arms, frame, min(MAX_STEPS, 479 - self.t))
            except Uncertain as exc:
                failure = str(exc)
                break
            self.mark(
                "propose",
                **sweep.dump(),
                residual=[*(sweep.held - frame.pad.shape.center), sweep.yaw],
                **meta,
            )
            obs = yield from self.contact(obs, sweep)
        for arm in arms:
            obs = yield from self.drive(obs, arm, "return", arm.home, 1.0, dwell=3)
        if failure is not None:
            raise Blocked(failure)
        for arm in arms:
            if np.max(abs(arm.measured(obs["state"])[0] - arm.home)) > 0.035:
                raise Blocked("Arm not at rest")
        self.mark("finish_slide")
