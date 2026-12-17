"""Estimate the direction of a new slide solely from identified RGB-D surfaces."""

from collections import deque
from dataclasses import dataclass
from math import dist, isfinite
from statistics import median

from rua_relative.motion import Unclear, landmark

MINIMUM = 0.017
LIMIT = 0.078


@dataclass(frozen=True)
class Slide:
    vector: tuple
    direction: str
    observed: int


def direction(vector):
    if len(vector) != 2 or not all(map(isfinite, vector)):
        raise ValueError("Invalid displacement")
    dx, dy = vector
    if not MINIMUM <= dist(vector, (0, 0)) <= LIMIT:
        raise ValueError("Outside measured travel range")
    if min(abs(dx), abs(dy)) > 0.25 * max(abs(dx), abs(dy)):
        raise ValueError("Ambiguous cardinal direction")
    if abs(dx) > abs(dy):
        return "R" if dx > 0 else "L"
    return "U" if dy > 0 else "D"


class Watch:
    """The reference must first be identifiable and stationary, then move.

    An already stationary reference does not itself satisfy a future request.
    New samples must be consecutive and expose the same rigid surface.
    """

    def __init__(self, start, part, near):
        self.since = start
        self.part = part
        self.near = near
        self.last = start - 1
        self.samples = deque(maxlen=3)
        self.base = None
        self.origin = None
        self.ending = None
        self.log = []

    def feed(self, tick, frame):
        if tick <= self.last or (frame is not None and tick != frame.tick):
            raise ValueError("Repeated or stale frame")
        if tick != self.last + 1:
            self.samples.clear()
        self.last = tick
        if frame is None:
            self.samples.clear()
            self.log.append(dict(tick=tick, status="missing"))
            return None
        try:
            current = landmark(frame, self.part, self.near)
        except Unclear:
            self.samples.clear()
            self.log.append(
                dict(tick=tick, status="uncertain", fingerprint=frame.fingerprint)
            )
            return None
        self.samples.append(current.xy)
        self.log.append(
            dict(
                tick=tick,
                status="seen",
                fingerprint=frame.fingerprint,
                xy=list(current.xy),
            )
        )
        if (
            len(self.samples) < 3
            or max(dist(x, y) for x in self.samples for y in self.samples) > 0.0018
        ):
            return None
        centre = tuple(median(col) for col in zip(*self.samples))
        if self.base is None:
            if dist(centre, self.near) > 0.008:
                return None
            self.base = centre
            self.origin = frame
            return None
        movement = tuple(b - a for a, b in zip(self.base, centre))
        try:
            observed = direction(movement)
        except ValueError:
            return None
        self.ending = frame
        return Slide(movement, observed, tick)
