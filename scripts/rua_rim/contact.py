"""Parallel-jaw manipulation of surfaces wider than the gripper.

Each candidate straddles a measured rim. The simulator action type below
explicitly permits two different support heights. No hardware path uses it.
"""

from dataclasses import asdict, dataclass
import math
import numpy as np
from scipy.spatial.transform import Rotation
from gpt_g1.agent_contracts import AxisAlignment
from servo import Servo, MotionStop, Refusal
from rings import detect


@dataclass(frozen=True)
class EdgeTransfer:
    step: int
    source: str
    destination: str
    yaw: float
    grip: tuple
    release: tuple
    transit: float
    alignments: tuple
    normal_deg: int
    rim_depth: float

    def dump(self):
        return asdict(self)


def choose(frame, table, items, source, destination, hand):
    s = items[source]
    d = items[destination]
    if s.top - s.basin < 0.020 or s.coverage < 18 or s.radius < 0.034:
        raise Refusal("Insufficient measured rim depth or coverage")
    if d.radius < 0.85 * s.radius or d.basin > table + 0.23:
        raise Refusal("No receiving support of adequate size")
    if math.dist(s.xy, d.xy) < max(s.radius, d.radius):
        raise Refusal("Overlapping supports")
    points = frame.points()[::5, ::5].reshape(-1, 3)
    points = points[
        (np.abs(points[:, :2]).max(axis=1) < 0.44) & (points[:, 2] > table + 0.017)
    ]
    # Do not route over the manipulator's own silhouette. Use only current
    # proprioception and the visible wrist envelope, never a segmentation ID.
    local = (points - hand[:3]) @ Rotation.from_quat(hand[3:7]).as_matrix()
    own = (
        (local[:, 2] < 0.014)
        & (local[:, 2] > -0.245)
        & (np.abs(local[:, 0]) < 0.067)
        & (np.abs(local[:, 1]) < 0.112)
    )
    points = points[~own]
    span = np.asarray(d.xy) - s.xy
    along = np.clip(((points[:, :2] - s.xy) @ span) / (span @ span), 0, 1)
    near = np.linalg.norm(points[:, :2] - s.xy - along[:, None] * span, axis=1)
    relief = points[(near < s.radius + 0.007) & (points[:, 2] < table + 0.37), 2]
    # A tilted vessel needs the local lip, not the highest pixel anywhere on it.
    depth = min(0.015, (s.top - s.basin) * 0.36)
    offset = s.radius - 0.006
    elevations = np.asarray(s.slope)
    options = []
    for angle in (270, 90, 150, 210, 180, 120, 240, 60, 300, 30, 330, 0):
        v = np.array([math.cos(math.radians(angle)), math.sin(math.radians(angle))])
        off = offset * v
        jaw = np.asarray(s.xy) + off
        end = np.asarray(d.xy) + off
        tangent = np.array([v[1], -v[0]])
        yaw = math.radians(angle % 180 - 90)
        local = s.top + float(elevations @ off)
        z = local - depth
        # Use the observed floor-to-lip height plus a small release gap.
        landing = d.basin + local - s.basin + 0.014 - depth
        if min(z, landing) < table + 0.017 or max(z, landing) > table + 0.31:
            continue
        top = max(
            s.top + (0.09 if 0.12 < s.top - table < 0.25 else 0.079),
            d.top + 0.108,
            landing + 0.055,
            local + 0.069,
        )
        if len(relief):
            top = max(top, float(np.quantile(relief, 0.99)) + (s.top - s.basin) + 0.018)
        if top > table + 0.405:
            continue
        # Screen the two open fingers on entry. The rim itself must remain
        # between the pads. Test measured heights, never object IDs.
        delta = points[:, :2] - jaw
        across = delta @ v
        narrow = np.abs(delta @ tangent) < 0.012
        finger = (
            narrow & (abs(abs(across) - 0.044) < 0.010) & (points[:, 2] > z - 0.010)
        )
        if np.count_nonzero(finger) > 2:
            continue
        palm = (
            (abs(across) < 0.101)
            & (abs(delta @ tangent) < 0.024)
            & (points[:, 2] > z + 0.032)
        )
        if np.count_nonzero(palm) > 3:
            continue
        # Prefer the near edge on a long reach. Keep angular excursions small
        # on easy grasps. The opposite rim must fit the short inner finger.
        reach = np.linalg.norm(jaw - [-0.30, 0])
        drop = np.linalg.norm(end - [-0.30, 0])
        cost = (
            max(0, reach - 0.33) * 1.8
            + max(0, drop - 0.36) * 0.76
            + 0.34 * reach
            + 0.15 * drop
            + 0.031 * abs(yaw)
            + 0.55 * abs(local - s.top)
            + 0.5 * max(0, abs(end[1]) - 0.19)
        )
        choice = EdgeTransfer(
            step=frame.step,
            source=source,
            destination=destination,
            yaw=yaw,
            grip=tuple(map(float, [*jaw, z])),
            release=tuple(map(float, [*end, landing])),
            transit=float(top),
            alignments=(
                AxisAlignment(1, "x", destination),
                AxisAlignment(1, "y", destination),
            ),
            normal_deg=angle,
            rim_depth=float(depth),
        )
        options.append((float(cost), choice))
    if not options:
        raise Refusal("Could not straddle an unobstructed rim")
    return min(options, key=lambda row: row[0])[1]


class Pinch(Servo):
    def __init__(self, state, advance, photo, *, witness):
        super().__init__(state, advance, photo)
        self.witness = witness

    def run(self, route):
        initial = self.feedback[:3].copy()
        up = route.transit
        grab = np.asarray(route.grip)
        release = np.asarray(route.release)
        first = np.r_[grab[:2], up]
        last = np.r_[release[:2], up]
        yaw = route.yaw
        self.drive(first, yaw, False, "approach", tolerance=0.008)
        self.drive(grab, yaw, False, "descend", sustain=1, tolerance=0.0045)
        self.drive(grab, yaw, True, "close", sustain=11, tolerance=0.007, limit=18)
        gap = float(self.feedback[7])
        self.witness.update(closed_m=gap)
        if not 0.0015 < gap < 0.035:
            self.drive(grab, yaw, False, "reopen", sustain=8, tolerance=0.007)
            self.drive(first, yaw, False, "withdraw", tolerance=0.008)
            raise MotionStop("No thin rim between the fingers")
        self.drive(first, yaw, True, "lift", sustain=2, tolerance=0.008)
        self.witness.update(
            lifted_m=float(self.feedback[7]), rise=float(self.feedback[2] - grab[2])
        )
        if self.feedback[7] < 0.0015 or self.feedback[2] - grab[2] < 0.048:
            raise MotionStop("No retained edge at lift")
        self.drive(last, yaw, True, "carry", sustain=1, tolerance=0.009)
        if self.feedback[7] < 0.0015:
            raise MotionStop("No retained edge on arrival")
        self.drive(release, yaw, True, "lower", sustain=1, tolerance=0.009)
        self.drive(release, yaw, False, "open", sustain=10, tolerance=0.009)
        if self.feedback[7] < 0.067:
            raise MotionStop("Could not release")
        self.drive(last, yaw, False, "withdraw", tolerance=0.009, sustain=3)
        self.drive(initial, 0, False, "clear", tolerance=0.010, sustain=10)


def evidence(frame, s, d):
    table, items = detect(frame)
    found = []
    for k, item in items.items():
        if (
            abs(item.radius - s.radius) > 0.006
            or abs((item.top - item.basin) - (s.top - s.basin)) > 0.012
        ):
            continue
        if (
            not 0.001 < item.basin - d.basin < 0.026
            or math.dist(d.xy, item.xy) > d.radius * 0.61
        ):
            continue
        found.append(k)
    vacated = not any(
        abs(item.radius - s.radius) < 0.006
        and math.dist(s.xy, item.xy) < 0.018
        and abs(item.top - s.top) < 0.016
        for item in items.values()
    )
    return dict(
        step=frame.step,
        table=table,
        items={k: v.dump() for k, v in items.items()},
        matched=found,
        vacated=vacated,
        confirmed=bool(vacated and len(found) == 1),
    )
