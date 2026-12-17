"""Select a lateral baseline for the existing X5 wrist RGB camera.

All geometry is computed from the public robot dimensions and the measured mount.
The preflight checks projections and hand clearance, not object identity.
"""

from dataclasses import dataclass
from math import pi
import numpy as np

from rua_dojo.arm import Blocked, TABLE
from rua_parallax.optics import Camera, SHIFT, OPTICAL, WRIST_FOCAL


def predict(arm, q):
    pivot, axis = arm.fk(q)
    return Camera(pivot + axis @ SHIFT, axis @ OPTICAL, WRIST_FOCAL)


@dataclass(frozen=True)
class View:
    arm: object
    joints: tuple
    target: tuple
    projected: tuple
    gap: float

    def dump(self):
        return dict(
            side=self.arm.side,
            joints=self.joints,
            estimated=self.target,
            pixels=self.projected,
            clearance=self.gap,
        )


def options(arm, xy):
    delta = np.asarray(xy) - arm.base[:2]
    radius = np.linalg.norm(delta)
    if not 0.14 < radius < 0.70:
        return
    radial = delta / radius
    across = np.array([radial[1], -radial[0]])
    aim = np.r_[xy, TABLE + 0.036]
    # Prefer nearly vertical optical axes. Look forward for longer reaches.
    for tilt, offset in ((pi / 6, 0.054), (0.68, 0.095), (0.71, 0.14), (0.71, 0.19)):
        for z in (0.24, 0.208, 0.181):
            joints = []
            samples = []
            score = 0.0
            for side in (-1.0, 1.0):
                tip = xy - offset * radial + side * 0.036 * across
                try:
                    q = arm.ik([*tip, TABLE + z], roll=0.0, tilt=tilt)
                    camera = predict(arm, q)
                    u, v = camera.project(aim)
                except Blocked:
                    break
                if not 136 <= u <= 504 or not 78 <= v <= 245:
                    break
                samples.append((float(u), float(v)))
                joints.append(q)
                score += abs(v - 181) + 0.4 * abs(u - 320)
            if len(joints) != 2:
                continue
            gap = min(arm.clearance(q, 0.044) for q in np.linspace(*joints, 9))
            if gap < 0.145:
                continue
            yield (
                score + 1300 * max(0, 0.18 - gap) + 80 * radius + 10 * tilt,
                View(arm, tuple(joints), tuple(aim), tuple(samples), gap),
            )


def plan(arms, xy):
    from rua_glide.route import aside

    choices = [v for a in arms for v in options(a, xy)]
    for score, view in sorted(choices, key=lambda v: v[0]):
        pose = aside(view.arm)
        if all(
            view.arm.clearance(q, 0.044) > 0.113
            for q in np.linspace(pose, view.joints[0], 17)
        ):
            return view
    raise Blocked("No supported wrist baseline")
