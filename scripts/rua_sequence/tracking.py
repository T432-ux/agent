"""Measured placement on a flat support using the same guarded contact servo as the tray task."""

from collections import deque
import math
import numpy as np

from control import Abort, Segment, Skill
from program import current_ref, compile_motion
from world import HOME, LO, HI


def stationary(samples):
    return len(samples) == 3 and all(math.dist(a, samples[-1]) < 0.003 for a in samples)


class Placement(Skill):
    """The grasp is bound to a physical surface. A moving landmark may rebind repeatedly."""

    def __init__(self, shot, source, term, goal, relative=None):
        self.shot, self.pick, self.term = shot, source, term
        self.initial = shot.regions[source]
        self.landmark = shot.regions[relative] if relative else None
        self.binding = compile_motion(shot, source, term, relative)
        self.place = np.array(self.binding["goal"])
        self.history = deque(maxlen=3)
        self.correction_count = self.unstable = 0
        self.cursor = self.steady = self.elapsed = 0
        self.goal = np.clip(goal, LO, HI)
        self.changes = []
        self.contact = False
        p = self.initial
        if not (0.024 < p.width < 0.067 and 0.033 < p.z < 0.071):
            raise ValueError("Insufficient observed grasp surface")
        grip = max(0.022, p.z * 0.51)
        high = 0.15

        def stage(name, xy, z, closed, dwell=0):
            pose = np.array([*xy, z, 0.0, 0.0, p.yaw, 0.008 if closed else 0.052])
            if np.any(pose < LO) or np.any(pose > HI):
                raise ValueError("Pose leaves the reachable workspace")
            return Segment(name, pose, dwell)

        self.segments = (
            stage("approach", p.xy, high, False),
            stage("descend", p.xy, grip, False, 1),
            stage("close", p.xy, grip, True, 4),
            stage("lift", p.xy, high, True),
            *(stage("carry", xy, high, True) for xy in self.binding["path"]),
            stage("lower", self.place, grip + 0.018, True, 1),
            stage("release", self.place, grip + 0.018, False, 3),
            stage("withdraw", self.place, high, False),
            Segment("clear", np.array(HOME), 3),
        )

    def track(self, view, actual):
        """Retarget only while carrying high. Never move a released or unknown load."""
        if self.landmark is None or self.phase != "carry":
            return None
        if not self.contact or actual[2] < 0.139 or actual[6] < 0.014:
            raise Abort("Elevated hold unavailable")
        try:
            key = current_ref(view, self.landmark)
        except ValueError:
            self.history.clear()
            self.unstable += 1
            if self.unstable > 12:
                raise Abort("Reference is no longer measurable")
            # Allow a temporary occlusion at transit height. Never start
            # lowering based only on a reference that disappeared.
            if math.dist(actual[:2], self.place) < 0.025:
                return {"waiting": True}
            return None
        measured = view.regions[key]
        self.history.append(measured.xy)
        drift = math.dist(measured.xy, self.landmark.xy)
        if drift <= 0.008:
            self.unstable = 0
            return None
        self.unstable += 1
        if self.unstable > 15:
            raise Abort("Reference has not settled")
        if not stationary(self.history):
            return {"waiting": True, "ref": key, "drift": drift}
        if self.correction_count >= 2:
            raise Abort("Reference moved too many times")
        target = np.asarray(measured.xy) + self.term.offset()
        if np.max(np.abs(target) / [0.29, 0.222]) > 1:
            raise Abort("Revision leaves workspace")
        if any(
            not o.same(self.initial)
            and math.dist(o.xy, target)
            < max(0.081, 0.5 * (self.initial.length + o.length) + 0.03)
            for o in view.regions.values()
        ):
            raise Abort("New landing area is occupied")
        previous = self.place.copy()
        # Realign the normal coordinate first, then the specified offset.
        # Keep the existing grasp, height, jaw setpoint and release checks.
        start = self.goal.copy()
        axis = 1 if self.term.direction in "LR" else 0
        amended = []
        for k in (axis, 1 - axis):
            start[k] = target[k]
            amended.append(Segment("carry", start.copy()))
        for leg in self.segments[self.cursor :]:
            if leg.phase == "carry":
                continue
            new = leg.target.copy()
            if leg.phase != "clear":
                new[:2] = target
            amended.append(Segment(leg.phase, new, leg.dwell))
        self.segments = self.segments[: self.cursor] + tuple(amended)
        self.steady = self.elapsed = self.unstable = 0
        self.correction_count += 1
        self.landmark = measured
        self.place = target
        return dict(
            waiting=False,
            ref=key,
            drift=drift,
            previous=previous.tolist(),
            target=target.tolist(),
            samples=list(self.history),
        )

    def check(self, view):
        """Make the final claim against a fresh outcome, including the relative constraint."""
        item = view.regions[current_ref(view, self.initial)]
        actual = None
        if self.landmark is not None:
            other = view.regions[current_ref(view, self.landmark)]
            actual = np.array(other.xy) + self.term.offset()
        expected = self.place if actual is None else actual
        error = math.dist(item.xy, expected)
        return dict(
            xy=list(item.xy),
            target=expected.tolist(),
            error=error,
            visible=error <= 0.012 and abs(self.initial.z - item.z) < 0.007,
        )
