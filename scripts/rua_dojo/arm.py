"""Plan limited joint steps for the simulated ARX X5 in the public RoboDojo release.

Dimensions and frames follow X5A.urdf and robot_config.yml. The centre line
between the jaw pads is 145 mm along link6 +X, the distal tip 157.57 mm.
Only the observed link pose and arm joints are needed to locate each base.
"""

from dataclasses import dataclass
from math import acos, asin, atan2, cos, hypot, pi, sin, sqrt
import numpy as np

TABLE = 0.765
PAD = 0.145
TIP = 0.15757
UPPER = 0.264
LOWER = hypot(0.245, 0.056)
ELBOW = atan2(0.056, 0.245)
WRIST = 0.06775 + 0.02895
OFFSET = 0.0005
STEP = 0.125
SIDES = ("left", "right")


class Blocked(ValueError):
    """No supported action from the available observations."""


def rx(a):
    c, s = cos(a), sin(a)
    return np.array([[1, 0, 0], [0, c, -s], [0, s, c]])


def ry(a):
    c, s = cos(a), sin(a)
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])


def rz(a):
    c, s = cos(a), sin(a)
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])


def matrix(q):
    if not 0.995 <= np.linalg.norm(q) <= 1.005:
        raise Blocked("Non-unit link quaternion")
    w, x, y, z = q / np.linalg.norm(q)
    return np.array(
        [
            [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
        ]
    )


def vector(x, n):
    a = np.asarray(x, dtype=float)
    if a.shape != (n,) or not np.isfinite(a).all():
        raise Blocked("Invalid measurement")
    return a


def wrap(a, period=2 * pi):
    return (a + period / 2) % period - period / 2


def link(joints):
    """Independent forward chain from the six published joint origins and axes."""
    a, b, c, d, e, f = vector(joints, 6)
    t1 = rz(a)
    t2 = t1 @ ry(b)
    t3 = t2 @ rx(3.1416) @ ry(c)
    t4 = t3 @ ry(d)
    t5 = t4 @ rz(e)
    t6 = t5 @ rx(-3.1416) @ rx(f)
    pos = (
        [0, 0, 0.1005]
        + t1 @ [0.02, 0, 0]
        + t2 @ [-0.264, 0, 0]
        + t3 @ [0.245, 0, -0.056]
        + t4 @ [0.06775, 0.0005, -0.0865]
        + t5 @ [0.02895, 0, 0.0865]
    )
    return pos, t6


def sensors(state, side):
    joints = vector(state[side + "_arm_joint_state"], 6)
    pose = vector(state[side + "_ee_pose"], 7)
    return joints, pose[:3], matrix(pose[3:])


@dataclass(frozen=True)
class Arm:
    side: str
    base: np.ndarray
    yaw: float
    home: np.ndarray

    @classmethod
    def observe(cls, side, state):
        q, t, r = sensors(state, side)
        p, o = link(q)
        mount = r @ o.T
        if np.linalg.norm(mount[:, 2] - [0, 0, 1]) > 0.005:
            raise Blocked("Unsupported base tilt")
        return cls(side, t - mount @ p, atan2(mount[1, 0], mount[0, 0]), q.copy())

    def fk(self, q):
        pos, r = link(q)
        b = rz(self.yaw)
        return self.base + b @ pos, b @ r

    def tcp(self, q):
        pos, r = self.fk(q)
        return pos + PAD * r[:, 0]

    def measured(self, state):
        q, pos, r = sensors(state, self.side)
        nominal, orientation = self.fk(q)
        if (
            np.linalg.norm(pos - nominal) > 0.006
            or np.linalg.norm(orientation - r) > 0.065
        ):
            raise Blocked("Encoder and link pose disagree")
        return q, pos + r[:, 0] * PAD

    def ik(self, point, normal=None, *, square=False, tilt=0, roll=None):
        """Downward elbow-up solution. Optional lean in the vertical plane of the reach."""
        px, py, pz = vector(point, 3) - self.base
        dist = hypot(px, py)
        if dist < 0.075 or not 0 <= tilt <= 0.72:
            raise Blocked("Reach is outside supported sector")
        az = atan2(py, px) + asin(OFFSET / dist)
        radius = sqrt(dist**2 - OFFSET**2)
        pitch = pi / 2 - tilt
        x = radius - 0.02 - (PAD + WRIST) * cos(pitch)
        z = pz - 0.1005 + (PAD + WRIST) * sin(pitch)
        length = hypot(x, z)
        if not 0.075 <= length < UPPER + LOWER - 0.003:
            raise Blocked("Point outside reach")
        angle = atan2(z, x) + acos(
            (length**2 + UPPER**2 - LOWER**2) / (2 * length * UPPER)
        )
        next_angle = atan2(z - UPPER * sin(angle), x - UPPER * cos(angle))
        shoulder = pi - angle
        elbow = shoulder + next_angle - ELBOW
        if roll is None:
            if normal is None:
                roll = 0.0
            else:
                delta = wrap(az + pi / 2 - normal, pi / 2 if square else pi)
                roll = atan2(sin(delta), cos(delta) * sin(pitch))
        q = np.array(
            [wrap(az - self.yaw), shoulder, elbow, shoulder - elbow - pitch, 0.0, roll]
        )
        if (
            not np.all(np.abs(q) < [2.2, 3.1, 3.1, 2.8, 1.0, 3.05])
            or np.linalg.norm(self.tcp(q) - point) > 0.0001
        ):
            raise Blocked("Inconsistent inverse geometry")
        return q

    def clearance(self, q, gap):
        """Conservative lowest finger endpoint relative to the published table plane."""
        p, r = self.fk(q)
        return (
            p[2]
            + min(TIP * r[2, 0], 0.087 * r[2, 0])
            - (gap + 0.004) * abs(r[2, 1])
            - 0.012 * abs(r[2, 2])
            - TABLE
        )


def stride(q, target, rate=STEP):
    delta = np.asarray(target) - q
    k = max(1, float(np.max(np.abs(delta))) / rate)
    return q + delta / k


def controls(state, side, q, grip):
    """Return one command per arm. The gripper channel is a prior setpoint, not a force sensor."""
    if side not in SIDES or not 0 <= grip <= 1:
        raise Blocked("Invalid actuator selection")
    out = {}
    for name in SIDES:
        a, g = name + "_arm_joint_state", name + "_ee_joint_state"
        observed = vector(state[a], 6)
        if name == side:
            if np.max(np.abs(q - observed)) > STEP + 1e-7:
                raise Blocked("Excessive step")
            out[a], out[g] = vector(q, 6), np.array([grip])
        else:
            out[a], out[g] = observed.copy(), vector(state[g], 1).clip(0, 1)
    return out
