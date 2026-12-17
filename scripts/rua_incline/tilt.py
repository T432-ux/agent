"""Experimental simulated transfer onto an inclined surface. Uses only RGB-D and hand feedback."""

from math import atan2, pi
import numpy as np
from scipy.spatial.transform import Rotation
from servo import MotionStop, Servo, Refusal

from .geometry import Z, normalize


def aligned(yaw):
    return Rotation.from_euler("z", yaw) * Rotation.from_euler("x", pi)


class Orient(Servo):
    def follow(self, xyz, rotation, closed, name, max_steps=76, settle=3):
        xyz = np.asarray(xyz)
        if not np.isfinite(xyz).all() or np.max(np.abs(xyz[:2])) > 0.42:
            raise Refusal("Outside the measured table")
        hit = 0
        close = 1.0 if closed else -1.0
        for i in range(max_steps):
            err = xyz - self.feedback[:3]
            rot = (rotation * Rotation.from_quat(self.feedback[3:7]).inv()).as_rotvec()
            if np.linalg.norm(err) < 0.006 and np.linalg.norm(rot) < 0.055:
                hit += 1
                if hit >= settle:
                    break
            else:
                hit = 0
            u = np.r_[
                np.clip(err * 19, -0.6, 0.6), np.clip(rot * 1.8, -0.23, 0.23), close
            ]
            self.feedback = self.advance(u, name)
            if closed and self.feedback[7] < 0.0055:
                raise MotionStop("Lost contact during orientation")
        gap = float(np.linalg.norm(self.feedback[:3] - xyz))
        angle = float(
            (rotation * Rotation.from_quat(self.feedback[3:7]).inv()).magnitude()
        )
        self.marks.append(
            dict(
                phase=name,
                target_m=xyz.tolist(),
                goal_quat=rotation.as_quat().tolist(),
                measured_m=self.feedback[:3].tolist(),
                jaw_mm=float(self.feedback[7]) * 1000,
                residual_mm=gap * 1000,
                radians=angle,
                steps=i + 1,
            )
        )
        if gap > 0.010 or angle > 0.085 or hit < settle:
            raise MotionStop("Pose or orientation not reached in " + name)


def deliver(
    hand,
    shaft,
    shelf,
    table,
    *,
    side=1,
    slide=0.012,
    clearance=0.009,
    ratio=1.0,
    rise=0.070,
):
    home = hand.feedback[:3].copy()
    up = np.asarray(shelf.uphill)
    edge = np.asarray(shelf.parallel)
    normal = np.asarray(shelf.normal)
    # Keep the fingertips clear of the face by closing parallel to the lower edge.
    yaw = atan2(side * edge[0], -side * edge[1])
    start = aligned(yaw)
    rotation = Rotation.from_rotvec(
        normalize(np.cross(Z, up)) * np.arccos(up[2]) * ratio
    )
    axis = rotation.apply(Z)
    desired = rotation * start
    heel = shelf.foot + up * slide + normal * (shaft.radius + clearance)
    release = heel + axis * shaft.grab
    above = release + normal * rise
    pad = np.r_[shaft.origin, table + shaft.grab]
    high = np.r_[shaft.origin, above[2]]
    if not shaft.height <= shelf.depth + 0.030 or high[2] > table + 0.425:
        raise Refusal("No room to turn the held body")
    hand.drive(high, yaw, False, "approach", tolerance=0.008)
    hand.drive(pad, yaw, False, "descend", sustain=2, tolerance=0.005)
    hand.drive(pad, yaw, True, "close", sustain=11, tolerance=0.007, limit=21)
    if not 0.006 < hand.feedback[7] < 0.042:
        raise MotionStop("Insufficient narrow grip")
    hand.drive(high, yaw, True, "lift", tolerance=0.008, sustain=3)
    if hand.feedback[7] < 0.006:
        raise MotionStop("Lost contact in lift")
    hand.follow(high, desired, True, "rotate")
    hand.follow(above, desired, True, "carry")
    hand.follow(release, desired, True, "lower")
    hand.follow(release, desired, False, "open", settle=10)
    if hand.feedback[7] < 0.06:
        raise MotionStop("Unconfirmed release")
    hand.follow(above, desired, False, "withdraw")
    hand.follow(high, start, False, "restore")
    hand.drive(home, 0.0, False, "clear", sustain=12, tolerance=0.010)
