"""Choose one reachable, connected part of an outline-guided path."""

from dataclasses import dataclass
from math import ceil, pi
from time import monotonic_ns

import numpy as np

from rua_dojo.arm import Blocked, wrap
from rua_glide.route import aside, clear, HIGH
from rua_steer.wrist import approach as target
from rua_steer.trim import align
from rua_steer.curves import trace, options
from rua_steer.edges import axis, support
from rua_span.actuator import scalar
from rua_slide.geometry import Uncertain

LOW = 0.018
GAP = 0.014
RELEASE = 0.014
PACE = 0.004
MAX_STEPS = 101


@dataclass(frozen=True)
class Sweep:
    arm: object
    points: np.ndarray
    roll: float
    grip: float
    held: np.ndarray
    yaw: float
    forward: bool

    def dump(self):
        return dict(
            side=self.arm.side,
            start=self.points[0, :2],
            end=self.points[-1, :2],
            ticks=len(self.points) - 1,
            roll=self.roll,
            grip=self.grip,
            path=self.points,
            prediction=self.held,
            predicted_yaw=self.yaw,
            forward=self.forward,
        )


def tail(pos, a):
    return pos - RELEASE * axis(a)


def reach(arm, points):
    """Check the complete measured-joint path including withdrawal and high travel."""
    outside = aside(arm)
    xy, a = points[0, :2], points[0, 2]
    high = target(arm, xy, HIGH, a)
    # Same approach is available with either finger leading.
    possible = []
    for increment in [0.0, pi, -pi]:
        r = high[-1] + increment
        if abs(r) <= 2.93:
            possible.append(r)
    if not possible:
        raise Blocked("No feasible wrist roll")
    viable = []
    for r in possible:
        try:
            enter = target(arm, xy, HIGH, a, r)
            if not clear(arm, outside, enter):
                continue
            q = target(arm, xy, LOW, a, r)
        except Blocked:
            continue
        viable.append((r, q))
    if not viable:
        raise Blocked("Unreachable entry")
    best = None
    for roll, q in viable:
        history = [q]
        for x, y, theta in points[1:]:
            try:
                qp = target(arm, [x, y], LOW, theta, q[-1])
            except Blocked:
                break
            if np.max(np.abs(qp - q)) > 0.105:
                break
            history.append(qp)
            q = qp
        # Try shorter prefixes only when the return is unreachable.
        for j in range(len(history) - 1, 5, -1):
            loc = tail(points[j, :2], points[j, 2])
            try:
                low = target(arm, loc, LOW, points[j, 2], history[j][-1])
                up = target(arm, loc, HIGH, points[j, 2], low[-1])
                if not clear(arm, up, outside):
                    continue
            except Blocked:
                continue
            score = j - 1.4 * abs(roll) - 0.6 * abs(up[-1])
            if best is None or score > best[0]:
                best = (score, j, roll)
            break
    if best is None:
        raise Blocked("No continuous measured stroke")
    return best


def waypoints(start, yaw, guide, depth, slip, moves, limit):
    forward = moves[0].distance > 0
    phi = yaw + guide.heading
    heading = phi if forward else phi + pi
    offset = guide.plane(forward) - depth
    # Start with the pads free of the surface. Hold the separation fixed
    # until the arm is clear of the workpiece again.
    n = ceil(GAP / PACE)
    points = [
        [*(start + (offset - a) * axis(heading)), heading]
        for a in np.linspace(GAP, 0, n + 1)
    ]
    states = [[*start, yaw]] * (n + 1)
    for center, a, fwd, _ in trace(start, phi + slip, moves, step=PACE):
        if fwd != forward or len(points) > limit:
            break
        orient = a - slip
        direction = orient if forward else orient + pi
        xy = center + offset * axis(direction)
        # Never reach the edge of the estimated work plane.
        if np.any(np.abs(xy) > [0.540, 0.291]):
            break
        points.append([*xy, direction])
        states.append([*center, wrap(orient - guide.heading)])
    return np.array(points), np.array(states), forward


def plan(arms, frame, limit=MAX_STEPS):
    now = monotonic_ns()
    start, body_yaw = frame.pose.center, frame.pose.yaw
    ref = frame.pad.shape
    guide = support(ref)
    # The public finger mesh uses a convex collision hull. In the band
    # reached by a thin prism its forward edge grows behind the distal plane.
    depth = 0.005 + 0.36 * min(0.014, max(0.0, frame.pose.height - LOW + 0.01257))
    near = align(frame, guide, depth, limit, reach, arms, Sweep, now)
    if near is not None:
        return near
    grip = scalar(guide.half_span - 0.0023)
    options_ranked = sorted(
        options(guide, start, ref.center, body_yaw), key=lambda x: x[0]
    )
    best = None
    tested = 0
    for cost, slip, moves in options_ranked:
        if best is not None and cost > best[0] + 0.005:
            break
        if tested >= 15:
            break
        if any(
            np.any(np.abs(center) > [0.524, 0.280])
            for center, *_ in trace(
                start, guide.heading + body_yaw + slip, moves, 0.013
            )
        ):
            continue
        points, states, forward = waypoints(
            start, body_yaw, guide, depth, slip, moves, min(limit, MAX_STEPS)
        )
        if len(points) < 7:
            continue
        tested += 1
        for arm in arms:
            try:
                _, j, roll = reach(arm, points)
            except Blocked:
                continue
            incomplete = j < len(points) - 1
            rank = cost + 0.0015 * abs(roll)
            if incomplete:
                rank += 0.023 + 0.00055 * (len(points) - j - 1)
                if j < 15:
                    rank += 0.1
            if best is None or rank < best[0]:
                proposal = Sweep(
                    arm,
                    points[: j + 1],
                    float(roll),
                    grip,
                    states[j, :2],
                    float(states[j, 2]),
                    forward,
                )
                best = (rank, proposal, slip, moves)
    if best is None:
        raise Uncertain("No continuous guided path to a matching mark")
    cost, proposal, slip, moves = best
    return proposal, dict(
        face=guide.heading,
        planes=list(guide.normal),
        span=guide.half_span,
        radius=guide.radius,
        depth=depth,
        slip=slip,
        score=cost,
        candidates=len(options_ranked),
        checked=tested,
        legs=[[leg.distance, leg.turn] for leg in moves],
        elapsed_ms=(monotonic_ns() - now) / 1e6,
    )
