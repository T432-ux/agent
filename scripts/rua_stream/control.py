"""Bounded, interruptible manipulation primitives for a simulated Cartesian gripper."""

from dataclasses import dataclass
import math

import numpy as np

from world import HI, HOME, LO

# All operator and planner requests meet at the same setpoint boundary.
AXES = ("x", "y", "z", "roll", "pitch", "yaw")
BUTTONS = tuple(k + s for k in AXES for s in ("-", "+")) + ("open", "close", "stop")
SPEED = np.array([0.014, 0.014, 0.010, 0.09, 0.09, 0.09, 0.009])


def button(current, key):
    if key not in BUTTONS:
        raise ValueError("Unknown control")
    target = np.array(current, float)
    if target.shape != (7,) or not np.isfinite(target).all():
        raise ValueError("Invalid controller state")
    if key in ("open", "close"):
        target[-1] = 0.052 if key == "open" else 0.008
    elif key != "stop":
        axis = AXES.index(key[:-1])
        target[axis] += (1 if key[-1] == "+" else -1) * (
            0.015 if axis < 3 else math.pi / 36
        )
    return np.clip(target, LO, HI)


def limit(current, goal):
    if not (np.isfinite(goal).all() and np.isfinite(current).all()):
        raise ValueError("Non-finite goal")
    if np.any(np.asarray(goal) < LO) or np.any(np.asarray(goal) > HI):
        raise ValueError("Outside simulated limits")
    return np.clip(current + np.clip(goal - current, -SPEED, SPEED), LO, HI)


@dataclass(frozen=True)
class Segment:
    phase: str
    target: np.ndarray
    dwell: int = 0


def route(shot, pick, place):
    """Generate one contact sequence using measured geometry, with no task vocabulary."""
    if pick not in shot.regions or place not in shot.regions:
        raise ValueError("Missing or partial reference")
    item = shot.regions[pick]
    tray = shot.regions[place]
    if item.kind != "piece" or tray.kind != "tray":
        raise ValueError("Expected a movable patch and a receiving surface")
    if not (0.024 < item.width < 0.067 and 0.033 < item.z < 0.071):
        raise ValueError("Surface outside the measured grasp envelope")
    if item.length + 0.022 > tray.width or math.dist(item.xy, tray.xy) < 0.09:
        raise ValueError("Insufficient deposit clearance")
    if shot.match(item) is None or shot.match(tray) is None:
        raise ValueError("Ambiguous correspondence")
    high = 0.15
    contact = max(0.022, item.z * 0.51)
    release = contact + 0.024

    def pose(obj, z, closed):
        pt = np.array([*obj.xy, z, 0, 0, item.yaw, 0.008 if closed else 0.052])
        if np.any(pt < LO) or np.any(pt > HI):
            raise ValueError("Workspace boundary")
        return pt

    return (
        Segment("approach", pose(item, high, False)),
        Segment("descend", pose(item, contact, False), 1),
        Segment("close", pose(item, contact, True), 4),
        Segment("lift", pose(item, high, True)),
        Segment("carry", pose(tray, high, True)),
        Segment("lower", pose(tray, release, True), 1),
        Segment("release", pose(tray, release, False), 3),
        Segment("withdraw", pose(tray, high, False)),
        Segment("clear", np.array(HOME), 3),
    )


class Abort(RuntimeError):
    pass


class Skill:
    """Advance one tick at a time. The caller supplies encoders and can interrupt any tick."""

    def __init__(self, shot, pick, place, start):
        self.shot, self.pick, self.place = shot, pick, place
        self.segments = route(shot, pick, place)
        self.cursor = 0
        self.steady = 0
        self.elapsed = 0
        self.goal = np.clip(start, LO, HI)
        self.changes = []
        self.contact = False

    @property
    def finished(self):
        return self.cursor == len(self.segments)

    @property
    def phase(self):
        return "done" if self.finished else self.segments[self.cursor].phase

    def redirect(self, tray, actual):
        """Replan from a confirmed hold at transit height without reopening the fingers."""
        if (
            not self.contact
            or self.phase not in ("carry", "lower")
            or actual[2] < 0.14
            or actual[6] < 0.014
        ):
            raise ValueError("No confirmed elevated hold")
        source = self.shot.regions[self.pick]
        if tray.kind != "tray" or tray.width < source.length + 0.022:
            raise ValueError("Select a visible receiving surface with clearance")
        if any(not lo <= x <= hi for lo, x, hi in zip(LO[:2], tray.xy, HI[:2])):
            raise ValueError("Receiver outside workspace")
        new = []
        for s in self.segments:
            if s.phase not in ("carry", "lower", "release", "withdraw"):
                new.append(s)
                continue
            goal = s.target.copy()
            goal[:2] = tray.xy
            new.append(Segment(s.phase, goal, s.dwell))
        self.segments = tuple(new)
        self.place = tray
        self.cursor = next(i for i, s in enumerate(self.segments) if s.phase == "carry")
        self.steady = self.elapsed = 0
        self.goal = np.clip(actual, LO, HI)
        self.goal[-1] = self.segments[self.cursor].target[-1]

    def advance(self, actual):
        if self.finished:
            raise Abort("Sequence already finished")
        s = self.segments[self.cursor]
        self.elapsed += 1
        if self.elapsed > 66:
            raise Abort("Servo did not settle at " + self.phase)
        if self.phase in ("lift", "carry", "lower") and actual[6] < 0.014:
            raise Abort("Lost contact")
        self.goal = limit(self.goal, s.target)
        diff = np.abs(s.target - actual)
        arrived = diff[:3].max() < 0.0035 and diff[3:6].max() < 0.035
        if s.target[-1] > 0.04:
            arrived = arrived and diff[-1] < 0.004
        self.steady = (
            self.steady + 1 if arrived and np.allclose(self.goal, s.target) else 0
        )
        if self.steady > s.dwell:
            if self.phase == "close":
                half = self.shot.regions[self.pick].width / 2
                if not max(0.014, half - 0.005) < actual[6] < half + 0.017:
                    raise Abort("Unconfirmed grasp")
                self.contact = True
            if self.phase == "release":
                self.contact = False
            self.changes.append([s.phase, self.elapsed, actual.tolist()])
            self.cursor += 1
            self.elapsed = self.steady = 0
        return self.goal.copy()
