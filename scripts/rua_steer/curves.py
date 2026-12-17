"""Short planar paths whose curvature and direction can change between contacts."""

from dataclasses import dataclass
from math import atan2, ceil, hypot, pi, sqrt

import numpy as np

from rua_slide.geometry import angle
from rua_steer.edges import axis, lateral, bearing


@dataclass(frozen=True)
class Leg:
    distance: float
    turn: float

    def move(self, start, heading, fraction=1.0):
        change = fraction * self.turn
        # Exact integration of a constant signed curvature including straight motion.
        length = self.distance * fraction * np.sinc(change / (2 * pi))
        return start + length * axis(heading + change / 2), heading + change


def arc(r, a, b):
    change = angle(b - a)
    return Leg(r * change, change)


def join(start, finish, a, b, scale):
    """Tangents and intersections of equal-radius turning circles.

    Reversing direction is allowed only after both fingers withdraw and the
    shape is measured again. The other legs here are lookahead, not commands.
    """
    for r in (scale, -scale):
        center = start + r * lateral(a)
        for s in (r, -r):
            last = finish + s * lateral(b)
            between = last - center
            length2 = float(between @ between) - (s - r) ** 2
            if length2 < -1e-12:
                continue
            for sign in (1, -1):
                length = sign * sqrt(max(0.0, length2))
                theta = bearing(between) - atan2(s - r, length)
                yield (arc(r, a, theta), Leg(length, 0.0), arc(s, theta, b))

        # A third turning circle can join the two when their centres
        # are less than four radii apart. This permits precise short turns.
        last = finish + r * lateral(b)
        delta = last - center
        d = hypot(*delta)
        if not 1e-8 < d <= 4 * scale:
            continue
        offset = lateral(bearing(delta)) * sqrt(max(0.0, (2 * scale) ** 2 - d**2 / 4))
        for middle in ((center + last) / 2 + offset, (center + last) / 2 - offset):
            first = bearing((center - middle) / r) - pi / 2
            second = bearing((last - middle) / r) - pi / 2
            yield (arc(r, a, first), arc(-r, first, second), arc(r, second, b))


def trace(start, a, legs, step=0.004):
    """Densely sample centre and orientation. Never skip an end point."""
    pos, heading = start, a
    for i, leg in enumerate(legs):
        n = max(1, ceil(abs(leg.distance) / step), ceil(abs(leg.turn) / 0.065))
        for k in range(1, n + 1):
            x, yaw = leg.move(pos, heading, k / n)
            yield x, yaw, leg.distance > 0, i
        pos, heading = x, yaw


def options(guide, start, finish, turn):
    a, b = guide.heading + turn, guide.heading
    delta = finish - start
    distance = hypot(*delta)
    # A small shift across the face can make the last stroke unnecessary.
    exact = angle(bearing(delta) - (a + b) * 0.5, pi)
    distort = [0.0, -0.095, 0.095]
    if abs(exact) <= 0.095:
        distort.append(exact)
    for slip in distort:
        for scale in (guide.radius, guide.radius * 1.32):
            for legs in join(start, finish, a + slip, b + slip, scale):
                moves = tuple(leg for leg in legs if abs(leg.distance) > 0.00025)
                if not moves:
                    continue
                switches = sum(
                    x.distance * y.distance < 0 for x, y in zip(moves, moves[1:])
                )
                total = sum(abs(leg.distance) for leg in moves)
                if total > distance + 0.65:
                    continue
                # Prefer an uninterrupted swing, avoid a last moment reversal
                # of a few mm, and budget for a new approach after each switch.
                pivot = sum(abs(leg.turn) for leg in moves)
                value = (
                    total
                    + switches * 0.115
                    + 0.043 * pivot
                    + abs(slip) * (0.055 + total * 0.24)
                )
                if (
                    len(moves) > 1
                    and abs(moves[0].distance) < 0.012
                    and moves[0].distance * moves[1].distance < 0
                ):
                    value += 0.075
                yield value, slip, moves
