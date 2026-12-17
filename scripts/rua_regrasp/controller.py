"""Observe a lift and optionally repeat a visibly missed pinch in simulation.

This policy has no access to intervention mode, index, actuator logs, object
IDs, reward or task type. Both ordinary and disturbed trials enter here.
"""

from hashlib import sha256
import math
import numpy as np

from rua_dojo.arm import Blocked, rz
from rua_dojo.vision import Patch
from rua_dojo_follow.agent import Controller as Baseline
from rua_parallax.grip import evidence, confirms
from rua_parallax.optics import wrist


def crop(obs, side, item, goal):
    camera = wrist(obs["state"], side)
    # Sample the visible interior of the predicted *stationary* top plane.
    a = item.width * np.linspace(-0.38, 0.38, 17)
    xy = np.stack(np.meshgrid(a, a), axis=-1).reshape(-1, 2)
    pts = np.column_stack((xy, np.zeros(len(xy)))) @ rz(item.yaw).T
    pts += [*item.xy, goal.floor + item.height]
    uv = np.rint(camera.project(pts)).astype(int)
    if uv.min() < 0 or (uv[:, 0] >= 640).any() or (uv[:, 1] >= 480).any():
        raise Blocked("Incomplete wrist reference")
    rgb = obs["vision"]["cam_" + side + "_wrist"]["color"]
    return rgb[uv[:, 1], uv[:, 0]].copy()


def decide(signals, delta):
    # Independently compare the two projections at both tolerances. Conflicting
    # hypotheses are never permission to open the gripper.
    held = any(confirms(m) for m in signals)
    rests = any(
        m["rest"]["share"] >= 0.56 and m["held"]["share"] <= 0.15 for m in signals
    )
    clear = all(m["held"]["share"] <= 0.35 for m in signals) or (
        signals[0]["held"]["share"] <= 0.08 and signals[0]["rest"]["share"] >= 0.70
    )
    if held and not rests:
        return "held"
    if rests and not held and clear and delta[0] <= 16 and delta[1] <= 44:
        return "rest"
    return "unknown"


def observe(obs, side, item, goal, reference):
    if reference is None:
        return dict(verdict="unknown", reason="No matched view before descent")
    try:
        image = obs["vision"]["cam_" + side + "_wrist"]["color"]
        signals = [
            evidence(image, obs["state"], side, item, goal, relative=r)
            for r in (True, False)
        ]
        current = crop(obs, side, item, goal)
        delta = np.abs(current.astype(int) - reference).mean(axis=1)
        diff = np.percentile(delta, [50, 90]).tolist()
        return dict(
            verdict=decide(signals, diff),
            signals=signals,
            change=diff,
            patch=sha256(current).hexdigest(),
        )
    except Blocked as exc:
        return dict(verdict="unknown", reason=str(exc))


class Controller(Baseline):
    def __init__(self, release, folder, *, recovery, **kwargs):
        super().__init__(release, folder, **kwargs)
        if recovery not in ("watch", "retry"):
            raise ValueError("Unknown response policy")
        self.recovery = recovery
        self.retried = False
        self.material = None
        self.reference = None

    def mark(self, event, **fields):
        if event == "bind":
            self.material = Patch(**fields["source"])
            self.reference = None
        super().mark(event, **fields)

    def inspect_grasp(self, obs, arm, goal, stage):
        proof = observe(obs, arm.side, self.material, goal, self.reference)
        self.mark("wrist", stage=stage, side=arm.side, **proof)
        return proof["verdict"]

    def straight(self, obs, arm, phase, goal, z, grip, *, dwell=1):
        if phase == "lower":
            try:
                self.reference = crop(obs, arm.side, self.material, goal)
            except Blocked:
                self.reference = None
            self.mark(
                "reference",
                patch=sha256(self.reference).hexdigest()
                if self.reference is not None
                else None,
            )
        obs = yield from super().straight(obs, arm, phase, goal, z, grip, dwell=dwell)
        if phase != "lift":
            return obs
        seen = self.inspect_grasp(obs, arm, goal, "initial")
        if self.recovery == "watch" or seen == "held":
            return obs
        if seen != "rest" or self.retried:
            raise Blocked("Lift remains uncertain or retry already used")
        q, where = arm.measured(obs["state"])
        if math.dist(where, [*goal.xy, z]) > 0.006 or z - goal.low < 0.065:
            raise Blocked("No matched overhead pose")
        # A second exposure without opening must also support the resting
        # hypothesis. A stationary command is still a real simulator step.
        obs = yield from self.drive(obs, arm, "recheck", q, grip, dwell=2)
        if self.inspect_grasp(obs, arm, goal, "repeat") != "rest":
            raise Blocked("No repeated evidence of an empty grasp")
        self.retried = True
        self.mark("retry", side=arm.side)
        obs = yield from self.drive(obs, arm, "reopen", q, 1.0, dwell=5)
        if self.inspect_grasp(obs, arm, goal, "clear") != "rest":
            raise Blocked("Target changed before repeat descent")
        # Reuse only the vertical approach to the same measured support.
        obs = yield from super().straight(obs, arm, "relower", goal, goal.low, 1.0)
        obs = yield from self.drive(
            obs, arm, "reclose", goal.at(arm, goal.low), grip, dwell=5, close=True
        )
        obs = yield from super().straight(
            obs, arm, "relift", goal, z, grip, dwell=dwell
        )
        if self.inspect_grasp(obs, arm, goal, "result") != "held":
            raise Blocked("Repeated lift unconfirmed")
        return obs
