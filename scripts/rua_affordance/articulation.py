"""Measured poses and bounded feedback for sliding, rotating and pushing contacts.

This module has only proprioception and point estimates from the active camera.
"""

import math

import numpy as np
from scipy.spatial.transform import Rotation

from servo import Servo, MotionStop, Refusal


def difference(a, b):
    return (a - b + math.pi / 2) % math.pi - math.pi / 2


def unit(a):
    return np.array([math.cos(a), math.sin(a)])


def span(f, direction):
    s = unit(f.yaw)
    return (
        abs(s @ direction) * f.length + abs(s[::-1] @ (direction * [-1, 1])) * f.width
    ) / 2


def front(source, reference):
    front = np.array([1.0, 0.0])
    return (
        np.asarray(reference.xy)
        + (span(reference, front) + span(source, front) + 0.018) * front
    )


class Contact(Servo):
    def pose(
        self,
        target,
        desired,
        close,
        phase,
        *,
        sustain=0,
        speed=0.85,
        tol=0.004,
        limit=None,
    ):
        """Approach an inclined contact. Never continue an untracked insertion."""
        if np.max(abs(target[:2])) > 0.425:
            raise Refusal("Inclined target leaves the workspace")
        n = 0
        gap = np.linalg.norm(target - self.feedback[:3])
        if limit is None:
            limit = 22 + int(gap / 0.008) + sustain
        for _ in range(limit):
            error = target - self.feedback[:3]
            turn = (desired * Rotation.from_quat(self.feedback[3:7]).inv()).as_rotvec()
            if np.linalg.norm(error) < tol and np.linalg.norm(turn) < 0.075:
                if n >= sustain:
                    break
                n += 1
            else:
                n = 0
            self.feedback = self.advance(
                np.r_[
                    np.clip(error * 24, -speed, speed),
                    np.clip(turn * 2, -0.55, 0.55),
                    1 if close else -1,
                ],
                phase,
            )
        gap = float(np.linalg.norm(target - self.feedback[:3]))
        turn = float(
            (desired * Rotation.from_quat(self.feedback[3:7]).inv()).magnitude()
        )
        self.marks.append(
            dict(
                phase=phase,
                target_m=target.tolist(),
                measured_m=self.feedback[:3].tolist(),
                jaw_mm=round(float(self.feedback[7]) * 1000, 2),
                residual_mm=round(gap * 1000, 2),
                angular_error=turn,
                desired=desired.as_quat().tolist(),
            )
        )
        if gap > 0.018 or turn > 0.18:
            raise MotionStop("Lost the requested contact pose during " + phase)

    def pull(self, scene, p):
        # Incline the wrist about the measured horizontal bar. Both open
        # fingers must fit between adjacent pulls. A low palm may sweep a
        # vessel in the foreground even if the pull itself could pass.
        if (
            p.form != "pull"
            or not 0.043 < p.top - scene.table < 0.28
            or p.length < 0.062
        ):
            raise Refusal("Insufficient stand-off or span for an inclined grasp")
        normal = np.r_[p.normal, 0.0]
        origin = np.r_[p.xy, p.top]
        length = float(np.clip(p.length * 1.74, 0.120, 0.163))
        low = p.top - scene.table < 0.09
        for peer in scene.items.values():
            if peer.form == "pull":
                continue
            vec = np.asarray(peer.xy) - p.xy
            along = vec @ normal[:2]
            across = np.linalg.norm(vec - along * normal[:2])
            if peer.top < p.top - 0.078:
                # Leave a vertical return path to low objects under the
                # translating front instead of covering their grasp band.
                if 0.10 < along and across < 0.056 + peer.width / 2:
                    length = min(length, max(0.151, float(along) - 0.042))
                continue
            if (
                0.020 < along < length + 0.074 + peer.width / 2
                and across < 0.039 + peer.width / 2
            ):
                raise Refusal("Visible obstacle in the wrist path")
        # Local y points away from the panel. Keep the rotation closest to
        # the upright home pose modulo the mirror symmetry of the fingers.
        yaw = difference(p.yaw, 0.0)
        sign = 1 if np.array([-math.sin(yaw), math.cos(yaw)]) @ normal[:2] > 0 else -1
        desired = Rotation.from_euler("z", yaw) * Rotation.from_euler(
            "x", 180 - sign * 68, degrees=True
        )
        if low:
            desired = desired * Rotation.from_euler("z", 55, degrees=True)
        high = max(scene.table + 0.265, p.top + 0.101)
        pre = origin + 0.068 * normal
        self.pose(np.r_[pre[:2], high], desired, False, "orient", tol=0.009)
        self.pose(pre, desired, False, "align", tol=0.006)
        self.pose(
            origin, desired, False, "engage", speed=0.52, sustain=1, tol=0.004, limit=17
        )
        self.pose(origin, desired, True, "latch", sustain=9, tol=0.008, limit=14)
        if not 0.006 < self.feedback[7] < 0.058:
            raise MotionStop("No bar contact")
        self.pose(
            origin + length * normal,
            desired,
            True,
            "slide",
            speed=0.54,
            sustain=2,
            tol=0.007,
        )
        end = self.feedback[:3].copy()
        self.pose(end, desired, False, "unlatch", sustain=9, tol=0.007, limit=14)
        self.pose(
            end + 0.042 * normal, desired, False, "disengage", tol=0.008, limit=11
        )
        self.pose(
            np.r_[self.feedback[:2], high],
            Rotation.from_euler("x", math.pi),
            False,
            "upright",
            sustain=4,
            tol=0.010,
        )

    def push_closed(self, scene, p):
        if p.form != "pull":
            raise Refusal("No exposed pull to push back")
        n = np.asarray(p.normal)
        # Measure the nearest flush front from parallel, recessed neighbours.
        gaps = []
        for f in scene.items.values():
            if f.form == "pull" and f.normal == p.normal:
                d = np.asarray(p.xy) - f.xy
                length = float(d @ n)
                if 0.050 < length < 0.22 and np.linalg.norm(d - length * n) < 0.018:
                    gaps.append(length)
        if not gaps:
            for q in scene.items.values():
                if q.form != "plane" or q.top < p.top:
                    continue
                delta = np.asarray(p.xy) - q.xy
                clearance = float(delta @ n) - span(q, n)
                if (
                    np.linalg.norm(delta - (delta @ n) * n) < 0.04
                    and 0.093 < clearance < 0.23
                ):
                    gaps.append(clearance - 0.025)
        if not gaps:
            raise Refusal("Missing visual stop for closure")
        # Push the projecting grip with closed pads. Keep the wrist clear of
        # the grips above it, then retreat along the same line before opening.
        point = np.asarray(p.xy)
        start = point + 0.022 * n
        height = p.top + 0.010
        yaw = difference(p.yaw, 0.0)
        sign = 1 if np.array([-math.sin(yaw), math.cos(yaw)]) @ n > 0 else -1
        q = Rotation.from_euler("z", yaw) * Rotation.from_euler(
            "x", 180 - sign * 45, degrees=True
        )
        q = q * Rotation.from_euler("z", sign * 88, degrees=True)
        self.pose(np.r_[start, scene.table + 0.275], q, True, "above", tol=0.009)
        self.pose(np.r_[start, height], q, True, "align", tol=0.008)
        end = point - (max(gaps) - 0.009) * n
        self.pose(np.r_[end, height], q, True, "push", speed=0.45, tol=0.011, sustain=8)
        self.pose(np.r_[start, height], q, True, "retreat", tol=0.011)
        self.drive(
            np.r_[start, scene.table + 0.275],
            0.0,
            False,
            "clear",
            tolerance=0.01,
            sustain=6,
        )

    def rotate(self, scene, p, sign):
        if p.form != "tab" or p.length < 0.032 or p.width > 0.055:
            raise Refusal("No exposed narrow rotational grip")
        height = max(scene.table + 0.017, p.top - 0.014)
        target = np.r_[p.xy, height]
        high = np.r_[p.xy, scene.table + 0.252]
        yaw = p.yaw
        self.drive(high, yaw, False, "above", tolerance=0.006)
        self.drive(target, yaw, False, "down", tolerance=0.005)
        self.drive(target, yaw, True, "close", sustain=9, tolerance=0.006)
        if self.feedback[7] < 0.008:
            raise MotionStop("No turning contact")
        yaw += math.radians(68) * sign
        self.drive(target, yaw, True, "turn", sustain=3, tolerance=0.01)
        self.drive(target, yaw, False, "open", sustain=9, tolerance=0.015)
        self.drive(high, yaw, False, "exit", sustain=4, tolerance=0.01)

    def push_front(self, scene, p, target):
        if p.form != "rim" or p.top - scene.table > 0.060:
            raise Refusal("Slide requires a low visible edge")
        delta = front(p, target) - p.xy
        dist = np.linalg.norm(delta)
        if dist < 0.018 or dist > 0.46:
            raise Refusal("Invalid slide distance")
        direction = delta / dist
        yaw = difference(math.atan2(direction[1], direction[0]) + math.pi / 2, 0)
        start = np.asarray(p.xy) - direction * (p.width * 0.5 + 0.05)
        end = front(p, target) - direction * (p.width * 0.5 + 0.017)
        if np.max(np.abs(np.r_[start, end])) > 0.40:
            raise Refusal("Insufficient sliding clearance")
        for f in scene.items.values():
            if f is p or f.form == "pull":
                continue
            v = np.asarray(f.xy) - p.xy
            d = np.clip(direction @ v, 0, dist)
            nearest = v - d * direction
            norm = np.linalg.norm(nearest)
            if norm < 0.001 or norm < span(f, nearest / norm) + p.width * 0.5 - 0.005:
                raise Refusal("Occupied slide corridor")
        depth = scene.table + 0.012
        self.drive(
            np.r_[start, scene.table + 0.23], yaw, True, "preshape", tolerance=0.009
        )
        self.drive(np.r_[start, depth], yaw, True, "align", tolerance=0.006)
        q = Rotation.from_euler("z", yaw) * Rotation.from_euler("x", math.pi)
        self.pose(
            np.r_[end, depth],
            q,
            True,
            "push",
            speed=0.22,
            tol=0.007,
            sustain=3,
            limit=round(dist / 0.002) + 40,
        )
        self.drive(
            np.r_[end - direction * 0.035, depth + 0.018],
            yaw,
            True,
            "retreat",
            tolerance=0.007,
        )
        self.drive(
            np.r_[end, scene.table + 0.23],
            yaw,
            False,
            "clear",
            tolerance=0.009,
            sustain=5,
        )
