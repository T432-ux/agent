"""Closed-loop vertical strokes on visible controls in the local X5 simulation."""

from math import hypot
import numpy as np

from rua_dojo.arm import Arm, Blocked, PAD, SIDES, TABLE, TIP, controls, stride
from rua_revision.checkpoint import profile
from rua_steer.controller import Controller as OtherTools
from rua_tap.faces import locate, recover, observe
from rua_tap.menu import choose, parse

# Express vertical distances at the distal fingertip rather than the pad origin.
ZERO = TABLE + (TIP - PAD)
HIGH = 0.089
CLEAR = 0.064
LOW = 0.007
APERTURE = 0.20


def goal(side, cap, height):
    return side.ik([*cap.xy, ZERO + height], roll=0.0)


def route(arms, cap):
    options = []
    for arm in arms:
        try:
            start = goal(arm, cap, HIGH)
            heights = [goal(arm, cap, h) for h in np.linspace(HIGH, LOW, 15)]
        except Blocked:
            continue
        if any(
            arm.clearance(arm.home + t * (start - arm.home), 0.044) < 0.058
            for t in np.linspace(0, 1, 31)
        ):
            continue
        if min(arm.clearance(q, 0.012) for q in heights) < 0.004:
            continue
        options.append((hypot(*(arm.base[:2] - cap.xy)), arm.side, arm, start))
    if not options:
        raise Blocked("No vertical approach")
    _, _, arm, start = min(options)
    return arm, start


class Controller(OtherTools):
    def __init__(self, *args, choose_controls=choose, **kwargs):
        super().__init__(*args, **kwargs)
        self.choose_controls = choose_controls

    def move(self, obs, arm, cap, z):
        q, pt = arm.measured(obs["state"])
        if hypot(*(pt[:2] - cap.xy)) > 0.015:
            raise Blocked("Lateral displacement during press")
        target = goal(arm, cap, z)
        step = stride(q, target, 0.095)
        if arm.clearance(step, 0.012) < 0.004:
            raise Blocked("Press below clearance")
        return controls(obs["state"], arm.side, step, APERTURE)

    @staticmethod
    def height(arm, obs):
        return float(arm.measured(obs["state"])[1][2] - ZERO)

    def vertical(self, obs, arm, cap, phase, dest):
        self.phase = phase
        settled = 0
        for _ in range(18):
            curr = self.height(arm, obs)
            settled = settled + 1 if abs(dest - curr) < 0.0025 else 0
            if settled >= 2:
                return obs
            h = curr + max(-0.013, min(0.013, dest - curr))
            obs = yield self.move(obs, arm, cap, h)
        raise Blocked("Release not observed")

    def stroke(self, obs, arm, cap, label, rep):
        self.phase = "press"
        trace = []
        z = self.height(arm, obs)
        wait = 0
        for _ in range(15):
            cmd = max(LOW, z - 0.008)
            obs = yield self.move(obs, arm, cap, cmd)
            height = self.height(arm, obs)
            # Stop loading on a plateau. Never start a second attempt within
            # one cycle, even if the contact indication is inconclusive.
            wait = (
                wait + 1
                if z - height < 0.0015 and (height - cmd > 0.003 or cmd == LOW)
                else 0
            )
            trace.append([cmd, height])
            z = height
            if wait >= 2:
                break
        else:
            raise Blocked("No bounded vertical stop")
        inferred = bool(z - LOW > 0.003 and trace[-1][1] - trace[-1][0] > 0.003)
        self.mark(
            "bottom",
            key=label,
            rep=rep,
            side=arm.side,
            path=trace,
            contact=inferred,
            rim=observe(obs["vision"]["cam_head"]["color"], cap),
        )
        obs = yield from self.vertical(obs, arm, cap, "lift_button", CLEAR)
        top = self.height(arm, obs)
        self.mark(
            "released",
            key=label,
            rep=rep,
            side=arm.side,
            height=top,
            rim=observe(obs["vision"]["cam_head"]["color"], cap),
        )
        if z >= 0.056 or top - z < 0.008:
            raise Blocked("Insufficient vertical travel")
        return obs, inferred

    def run(self, obs):
        self.sample(obs)
        image = obs["vision"]["cam_head"]["color"]
        visible = locate(image)
        request = self.choose_controls(
            image, visible, self.instruction, profile(self.release)
        )
        self.mark(
            "keys", response=request, items={k: v.dump() for k, v in visible.items()}
        )
        seq = parse(request["text"], visible)
        if not seq:
            yield from super().run(obs)
            return
        arms = [Arm.observe(s, obs["state"]) for s in SIDES]
        for k, _ in seq:
            route(arms, visible[k])
        self.mark("schedule", groups=seq)
        count = inferred = 0
        for group, (key, n) in enumerate(seq):
            self.sample(obs)
            image = obs["vision"]["cam_head"]["color"]
            cap = recover(visible[key], locate(image))
            arm, start = route(arms, cap)
            self.mark(
                "bind",
                group=group,
                key=key,
                side=arm.side,
                cap=cap.dump(),
                rim=observe(image, cap),
            )
            obs = yield from self.drive(obs, arm, "approach", start, APERTURE, dwell=2)
            obs = yield from self.vertical(obs, arm, cap, "over_button", CLEAR)
            for i in range(n):
                obs, contact = yield from self.stroke(obs, arm, cap, key, i)
                count += 1
                inferred += int(contact)
            obs = yield from self.vertical(obs, arm, cap, "clear_button", HIGH)
            obs = yield from self.drive(obs, arm, "return", arm.home, 1.0, dwell=3)
            self.sample(obs)
            image = obs["vision"]["cam_head"]["color"]
            restored = recover(cap, locate(image))
            self.mark(
                "restored",
                group=group,
                key=key,
                cap=restored.dump(),
                rim=observe(image, restored),
            )
        for arm in arms:
            if (
                np.max(np.abs(arm.measured(obs["state"])[0] - arm.home)) > 0.035
                or obs["state"][arm.side + "_ee_joint_state"][0] < 0.95
            ):
                raise Blocked("Incomplete return")
        self.mark("cycles", completed=count, contact=inferred)
        if inferred != count:
            raise Blocked("Some cycles lack resistance evidence")
        self.mark("program_returned")
