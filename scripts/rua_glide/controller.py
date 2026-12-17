"""One model menu, followed by short measured movements and a fresh view."""

from time import monotonic_ns
import numpy as np

from rua_dojo.agent import Controller as Parent
from rua_dojo.arm import Arm, Blocked, SIDES, TABLE, controls, stride
from rua_revision.checkpoint import profile
from rua_slide.geometry import Uncertain
from rua_glide.camera import read
from rua_glide.menu import choose
from rua_glide.route import HIGH, LOW, STEP, GRIP, WIDTH, aside, target, plan, error


class Controller(Parent):
    def __init__(self, *args, select=choose, **kwargs):
        super().__init__(*args, **kwargs)
        self.select = select

    def follow(self, obs, arm, phase, xy, z, yaw, *, dwell=1):
        self.phase = phase
        stable = 0
        for _ in range(18):
            q, xyz = arm.measured(obs["state"])
            deviation = np.r_[xy, TABLE + z] - xyz
            stable = stable + 1 if np.linalg.norm(deviation) < 0.0028 else 0
            if stable > dwell:
                self.mark("at", xyz=xyz.tolist(), side=arm.side, phase=phase)
                return obs
            step = deviation / max(1.0, float(np.linalg.norm(deviation)) / 0.012)
            pt = xyz + step
            goal = target(arm, pt[:2], pt[2] - TABLE, yaw, q)
            command = stride(q, goal, 0.081)
            if arm.clearance(command, WIDTH) < 0.00065:
                raise Blocked("Low path would cross table")
            obs = yield controls(obs["state"], arm.side, command, GRIP)
        raise Blocked("Did not reach " + phase)

    def contact(self, obs, route):
        s, arm = route.stroke, route.arm
        high = target(arm, s.start, HIGH, s.yaw)
        obs = yield from self.drive(obs, arm, "above", high, GRIP, dwell=2)
        obs = yield from self.follow(obs, arm, "lower", s.start, LOW, s.yaw, dwell=2)
        self.phase = "slide"
        for i in range(1, s.ticks + 1):
            q, xyz = arm.measured(obs["state"])
            prev = s.start + s.unit * (STEP * (i - 1))
            if (
                np.linalg.norm(xyz[:2] - prev) > 0.018
                or abs(xyz[2] - TABLE - LOW) > 0.008
            ):
                raise Blocked("Contact path lost tracking")
            xy = s.start + s.unit * (STEP * i)
            goal = target(arm, xy, LOW, s.yaw, q)
            command = stride(q, goal, 0.082)
            if arm.clearance(command, WIDTH) < 0.00065:
                raise Blocked("Contact would cross table")
            obs = yield controls(obs["state"], arm.side, command, GRIP)
        obs = yield from self.follow(obs, arm, "settle", s.end, LOW, s.yaw, dwell=2)
        clear = s.end - s.unit * 0.010
        obs = yield from self.follow(obs, arm, "separate", clear, LOW, s.yaw)
        obs = yield from self.follow(obs, arm, "rise", clear, HIGH, s.yaw)
        return (yield from self.drive(obs, arm, "reveal", aside(arm), GRIP, dwell=3))

    def measure(self, obs, reference):
        self.sample(obs)
        now = monotonic_ns()
        frame = read(obs["vision"]["cam_head"]["color"], reference)
        delta = error(frame)
        self.mark(
            "measure",
            body=frame.object.box,
            mark=frame.pad.box,
            height=frame.pose.height,
            center=frame.pose.center,
            pad=frame.pad.shape.center,
            turn=delta.turn,
            gap=delta.gap,
            agreement=float(frame.pose.agreement),
            rival=frame.pose.alternative,
            elapsed_ms=(monotonic_ns() - now) / 1e6,
        )
        return frame

    def run(self, obs):
        self.sample(obs)
        decision = self.select(
            obs["vision"]["cam_head"]["color"], self.instruction, profile(self.release)
        )
        self.mark("select", response=decision)
        if decision["text"] == "G":
            yield from super().run(obs)
            return
        if decision["text"] != "P":
            raise Blocked("No operation selected")
        arms = [Arm.observe(k, obs["state"]) for k in SIDES]
        self.mark("survey", bases=[a.base for a in arms])
        for a in arms:
            obs = yield from self.drive(obs, a, "park", aside(a), GRIP, dwell=3)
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
                if j >= 7 or self.t > 480:
                    break
                route, meta = plan(arms, frame, min(62, 550 - self.t - 61))
            except Uncertain as exc:
                failure = str(exc)
                break
            s = route.stroke
            self.mark(
                "propose",
                side=route.arm.side,
                start=s.start,
                end=s.end,
                yaw=s.yaw,
                ticks=s.ticks,
                residual=route.prediction,
                cost=route.score,
                **meta,
            )
            obs = yield from self.contact(obs, route)
        for arm in arms:
            obs = yield from self.drive(obs, arm, "return", arm.home, 1.0, dwell=3)
        if failure is not None:
            raise Blocked(failure)
        for arm in arms:
            if np.max(abs(arm.measured(obs["state"])[0] - arm.home)) > 0.035:
                raise Blocked("Arm not at rest")
        self.mark("finish_slide")
