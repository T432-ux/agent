"""Pure numerical C2 interpolation; NOT an IK or collision planner.

Quintic segments share velocities at transit points and zero acceleration at
knots. A global time scale bounds derivatives using Bernstein convex hulls.
The mock backend uses Cartesian coordinates; hardware paths need independent
robot-specific planning and validation, including any blending deviation.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import math
from bisect import bisect_right

from .agent_contracts import AgentError, number


def _derivative(coefficients: tuple[float, ...], order: int) -> tuple[float, ...]:
    for _ in range(order):
        coefficients = tuple(i * value for i, value in enumerate(coefficients) if i)
    return coefficients


def _bound(coefficients: tuple[float, ...]) -> float:
    degree = len(coefficients) - 1
    return max(abs(sum(coefficients[k] * math.comb(i, k) / math.comb(degree, k)
                      for k in range(i + 1))) for i in range(degree + 1))


def _subdivided_bound(coefficients: tuple[float, ...], depth: int = 6) -> float:
    """Tighten a Bernstein convex-hull bound without relying on sampled peaks.

    de Casteljau subdivision preserves the polynomial and convex-hull bound
    on each subinterval. This is a bound, not a root-finder approximation.
    """
    degree = len(coefficients) - 1
    pieces = [tuple(sum(coefficients[k] * math.comb(i, k) / math.comb(degree, k)
                        for k in range(i + 1)) for i in range(degree + 1))]
    for _ in range(depth):
        following = []
        for piece in pieces:
            level, left, right = piece, [piece[0]], [piece[-1]]
            while len(level) > 1:
                level = tuple((a+b)/2 for a, b in zip(level, level[1:]))
                left.append(level[0])
                right.append(level[-1])
            following.extend((tuple(left), tuple(reversed(right))))
        pieces = following
    return max(abs(value) for piece in pieces for value in piece)


def _evaluate(coefficients: tuple[float, ...], t: float) -> float:
    result = 0.0
    for value in reversed(coefficients):
        result = result * t + value
    return result


@dataclass(frozen=True)
class ContinuousPath:
    waypoints: tuple[tuple[float, ...], ...]
    coefficients: tuple[tuple[tuple[float, ...], ...], ...]
    segment_duration_s: float
    derivative_limits: tuple[float, float, float]
    coordinate_unit: str

    def tightened(self, margin: float = 1.02) -> ContinuousPath:
        """Opt-in same-geometry retiming under the existing derivative limits."""
        number(margin, "retiming margin", 1.01, 2.)
        duration = max([.02] + [
            (max(_subdivided_bound(_derivative(c, order))
                 for segment in self.coefficients for c in segment)
             / self.derivative_limits[order-1]) ** (1/order)
            for order in (1, 2, 3)])
        return replace(self, segment_duration_s=duration*margin)

    @property
    def duration_s(self) -> float:
        return len(self.coefficients) * self.segment_duration_s

    def sample(self, time_s: float, derivative: int = 0) -> tuple[float, ...]:
        if type(derivative) is not int or not 0 <= derivative <= 3:
            raise AgentError("invalid_path", "Derivative must be 0, 1, 2, or 3")
        number(time_s, "time_s", 0, self.duration_s + 1e-9)
        index = min(int(time_s / self.segment_duration_s), len(self.coefficients) - 1)
        local = min(1.0, (time_s - index * self.segment_duration_s) / self.segment_duration_s)
        return tuple(_evaluate(_derivative(c, derivative), local) / self.segment_duration_s ** derivative
                     for c in self.coefficients[index])

    def summary(self) -> dict:
        return {"waypoints": self.waypoints, "coordinate_unit": self.coordinate_unit,
                "duration_s": self.duration_s, "segment_duration_s": self.segment_duration_s,
                "derivative_limits": self.derivative_limits, "continuity": "C2",
                "transit_velocities": [self.sample(i * self.segment_duration_s, 1)
                                       for i in range(1, len(self.waypoints) - 1)],
                "collision_checked": False, "hardware_execution_ready": False}


def interpolate(waypoints, *, velocity=.15, acceleration=.3, jerk=1.0,
                coordinate_unit="meter") -> ContinuousPath:
    if coordinate_unit not in {"meter", "radian"}:
        raise AgentError("invalid_path", "Use meter or radian")
    if not isinstance(waypoints, (list, tuple)) or not 2 <= len(waypoints) <= 128:
        raise AgentError("invalid_path", "Expected 2..128 waypoints")
    if not all(isinstance(p, (list, tuple)) and 1 <= len(p) <= 14 for p in waypoints):
        raise AgentError("invalid_path", "Invalid waypoint dimension")
    dof = len(waypoints[0])
    if any(len(p) != dof for p in waypoints):
        raise AgentError("invalid_path", "Waypoint dimensions differ")
    points = tuple(tuple(number(v, "coordinate", -100, 100) for v in p) for p in waypoints)
    limits = tuple(number(v, "derivative limit", 1e-6, 100) for v in (velocity, acceleration, jerk))
    tangents = [(0.0,) * dof]
    for previous, point, following in zip(points, points[1:], points[2:]):
        before = tuple(b - a for a, b in zip(previous, point))
        after = tuple(b - a for a, b in zip(point, following))
        tangents.append(tuple(math.copysign(min(abs(a), abs(b)), a) if a * b > 0 else 0.0
                              for a, b in zip(before, after)))
    tangents.append((0.0,) * dof)
    segments = []
    for p0, p1, v0, v1 in zip(points, points[1:], tangents, tangents[1:]):
        segments.append(tuple((a, va, 0.0, 10 * (b-a) - 6*va - 4*vb,
                               -15 * (b-a) + 8*va + 7*vb, 6 * (b-a) - 3*va - 3*vb)
                              for a, b, va, vb in zip(p0, p1, v0, v1)))
    duration = max([.02] + [(max(_bound(_derivative(c, order)) for segment in segments for c in segment)
                            / limits[order - 1]) ** (1 / order) for order in (1, 2, 3)])
    return ContinuousPath(points, tuple(segments), duration * (1 + 1e-12), limits, coordinate_unit)


@dataclass(frozen=True)
class SCurvePath:
    """Synchronized straight joint legs with bounded piecewise-constant jerk.

    Each required waypoint has zero velocity and acceleration. Acceleration is
    continuous; no geometric corner is blended into unreviewed free space.
    """
    waypoints: tuple
    pieces: tuple  # (duration, per-coordinate power coefficients in seconds)
    piece_ends: tuple
    derivative_limits: tuple
    coordinate_unit: str

    @property
    def duration_s(self):
        return self.piece_ends[-1]

    def sample(self, time_s, derivative=0):
        if type(derivative) is not int or not 0 <= derivative <= 3:
            raise AgentError('invalid_path', 'Derivative must be 0, 1, 2, or 3')
        number(time_s, 'time_s', 0, self.duration_s+1e-9)
        index=min(bisect_right(self.piece_ends,time_s),len(self.pieces)-1)
        start=0. if index==0 else self.piece_ends[index-1]
        duration,coefficients=self.pieces[index]
        local=min(duration,max(0.,time_s-start))
        return tuple(_evaluate(_derivative(c,derivative),local) for c in coefficients)

    def summary(self):
        return dict(waypoints=self.waypoints,coordinate_unit=self.coordinate_unit,
            duration_s=self.duration_s,segment_durations_s=[p[0] for p in self.pieces],
            derivative_limits=self.derivative_limits,continuity='C2',
            profile='synchronized_straight_legs_with_bounded_jerk',
            waypoint_velocities='zero_at_required_waypoints',
            collision_checked=False,hardware_execution_ready=False)


def interpolate_scurve(waypoints, *, velocity=.1, acceleration=.15, jerk=.6,
                       coordinate_unit='radian', margin=1.03):
    """Rest-to-rest seven-phase scalar profiles, synchronized across joints.

    Scalar distance is the largest joint displacement, so all joint derivative
    magnitudes stay within the same limits. The 3% time margin lowers all peaks.
    """
    validated=interpolate(waypoints,velocity=velocity,acceleration=acceleration,
                          jerk=jerk,coordinate_unit=coordinate_unit)
    number(margin,'scurve time margin',1.01,2.)
    v,a,j=validated.derivative_limits
    pieces=[];ends=[];elapsed=0.
    for start,goal in zip(validated.waypoints,validated.waypoints[1:]):
        delta=tuple(b-x for x,b in zip(start,goal));distance=max(map(abs,delta))
        if distance<1e-12:
            pieces.append((.02,tuple((x,0.,0.,0.) for x in start)))
            elapsed+=.02;ends.append(elapsed);continue
        tj=min(a/j,math.sqrt(v/j));ta=max(0.,v/(j*tj)-tj)
        peak=j*tj*(tj+ta)
        minimum=peak*(2*tj+ta)
        cruise=max(0.,(distance-minimum)/peak)
        if distance<minimum:
            if distance>=2*a**3/j**2:
                tj=a/j
                ta=max(0.,(-3*tj+math.sqrt(tj*tj+4*distance/a))/2)
            else:
                tj=(distance/(2*j))**(1/3);ta=0.
        position=speed=accel=0.
        for duration,snap in zip((tj,ta,tj,cruise,tj,ta,tj),(j,0.,-j,0.,-j,0.,j)):
            if duration<=1e-12:continue
            scalar=(position,speed,accel/2,snap/6)
            coeffs=tuple(tuple((start[k] if power==0 else 0.)+
                delta[k]/distance*scalar[power]/margin**power for power in range(4))
                for k in range(len(start)))
            pieces.append((duration*margin,coeffs))
            elapsed+=duration*margin;ends.append(elapsed)
            position+=speed*duration+accel*duration**2/2+snap*duration**3/6
            speed+=accel*duration+snap*duration**2/2
            accel+=snap*duration
        if abs(position-distance)>1e-8 or abs(speed)>1e-8 or abs(accel)>1e-8:
            raise AgentError('invalid_path','S-curve endpoint integration failed')
    return SCurvePath(validated.waypoints,tuple(pieces),tuple(ends),validated.derivative_limits,coordinate_unit)
