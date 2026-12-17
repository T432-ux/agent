"""Choose a bounded contact using the two calibrated arms, without scene files."""

from dataclasses import dataclass
from math import pi, ceil, atan2, copysign
from time import monotonic_ns
from mujoco.rollout import rollout
import mujoco as mj
import numpy as np

from rua_dojo.arm import TABLE, Blocked, wrap
from rua_slide.geometry import angle, rotation, Uncertain
from rua_slide.plan import Stroke, STEP
from rua_slide.geometry import rectangles, Alignment

GAP = 0.016
DEPTH = 0.005
GRIP = 0.28
SPACING = 0.0019 + GRIP * 0.044
WIDTH = SPACING + 0.0015
LOW = 0.0168
HIGH = 0.080


def aside(arm):
    q = arm.home.copy()
    q[0] += copysign(1.27, -arm.base[0])
    return q


def target(arm, xy, z, heading, prior=None):
    # Keep the jaws across the stroke, even when crossing the canonical roll boundary.
    q = arm.ik([*xy, TABLE + z], heading + pi / 2)
    if prior is not None:
        q[-1] = prior[-1] + wrap(q[-1] - prior[-1], pi)
    if abs(q[-1]) >= 3.0 or arm.clearance(q, WIDTH) < 0.001:
        raise Blocked("Cannot maintain finger clearance")
    return q


def clear(arm, a, b):
    # Sample the whole joint interpolation, not just its endpoints.
    return all(arm.clearance(q, 0.044) > 0.044 for q in np.linspace(a, b, 15))


@dataclass(frozen=True)
class Route:
    arm: object
    stroke: Stroke
    score: float
    prediction: tuple


def select_arm(arms, stroke):
    choices = []
    for arm in arms:
        try:
            outside = aside(arm)
            entry = target(arm, stroke.start, HIGH, stroke.yaw)
            down = target(arm, stroke.start, LOW, stroke.yaw, entry)
            end = target(arm, stroke.end, LOW, stroke.yaw, down)
            up = target(arm, stroke.end, HIGH, stroke.yaw, end)
            if not clear(arm, outside, entry) or not clear(arm, up, outside):
                continue
        except Blocked:
            continue
        steps = float(np.max(abs(entry - outside)) + np.max(abs(up - outside)))
        choices.append((steps, arm))
    if not choices:
        raise Blocked("No continuous approach to the requested contact")
    return min(choices, key=lambda a: a[0])[1]


def error(f):
    return Alignment(
        f.pad.shape.center - f.pose.center,
        float(angle(-f.pose.yaw)),
        1 - f.pose.agreement,
    )


def approaches(shape, delta):
    edge = shape.boundary(0.0015)
    heading = atan2(delta.gap[1], delta.gap[0])
    axis, _ = rectangles(shape)
    far = np.linalg.norm(delta.gap) > 0.10
    directions = [
        heading + pi * i / 12 for i in (range(-2, 3) if far else range(-12, 12))
    ]
    directions.extend(axis + k * pi / 2 for k in range(4))
    scanned = []
    for a in directions:
        if any(abs(angle(a - old)) < 0.054 for old in scanned):
            continue
        scanned.append(a)
        unit, normal = rotation(a).T
        lateral = edge @ normal
        for offset in np.linspace(lateral.min() + 0.002, lateral.max() - 0.002, 9):
            mask = np.abs(lateral - offset) < WIDTH + 0.0008
            if not mask.any():
                continue
            onset = (edge[mask] @ unit).min() - GAP - DEPTH
            start = shape.center + onset * unit + offset * normal
            if np.all(np.abs(start) < [0.545, 0.305]):
                yield Stroke(start, unit, 0)


def fingertip_model(part, height):
    axis, boxes = rectangles(part)
    shapes = "".join(
        f'<geom type="box" pos="{x} {y} 0" size="{w} {length} {height / 2}" euler="0 0 {axis}"/>'
        for (x, y), w, length in boxes
    )
    fingers = "".join(
        f'<geom type="box" size="{DEPTH} .0015 .0081" pos="0 {sign * SPACING} 0" friction="1.1 .002 .0001"/>'
        for sign in (-1, 1)
    )
    xml = f"""<mujoco>
    <compiler angle="radian"/><option timestep=".004" iterations="18" cone="elliptic"/>
    <default><geom solref=".008 1" solimp=".96 .99 .0005" friction=".83 .003 .0001" density="650"/></default>
    <worldbody><geom type="plane" size="1 1 .01"/>
    <body pos="0 0 {height / 2}"><freejoint/>{shapes}</body>
    <body mocap="true">{fingers}</body></worldbody></mujoco>"""
    return mj.MjModel.from_xml_string(xml)


def plan(arms, frame, tick_limit=62):
    begin = monotonic_ns()
    delta = error(frame)
    part = frame.pose.body(frame.pad.shape)
    h = float(frame.pose.height)
    model = fingertip_model(part, h)
    sources = list(approaches(part, delta))
    if not sources:
        raise Uncertain("No usable contact")
    points = np.stack([s.start for s in sources])
    directions = np.stack([s.unit for s in sources])
    yaw = np.array([s.yaw for s in sources])
    distance = np.linalg.norm(delta.gap)
    ticks = min(tick_limit, ceil((distance + 0.040 + 0.04 * abs(delta.turn)) / STEP))
    if ticks < 5:
        raise Uncertain("Insufficient time to approach")
    lengths = np.arange(1, ticks + 1) * STEP
    paths = points[:, None, :] + directions[:, None, :] * lengths[None, :, None]
    count = round(0.04 / model.opt.timestep)
    t = np.arange(1, ticks * count + 1) * STEP / count
    command = np.zeros((len(sources), len(t), 7))
    command[:, :, :2] = (points - part.center)[:, None, :] + directions[:, None, :] * t[
        None, :, None
    ]
    command[:, :, 2] = LOW - 0.0044
    command[:, :, 3] = np.cos(0.5 * yaw[:, None])
    command[:, :, 6] = np.sin(0.5 * yaw[:, None])
    initial = np.zeros((len(sources), 1 + model.nq + model.nv))
    initial[:, 1 : model.nq + 1] = model.qpos0
    spec = mj.mjtState.mjSTATE_MOCAP_POS | mj.mjtState.mjSTATE_MOCAP_QUAT
    states, _ = rollout(
        model, [mj.MjData(model) for _ in range(4)], initial, command, control_spec=spec
    )
    x, y, z, w, i, j, k = states[:, count - 1 :: count, 1:8].transpose(2, 0, 1)
    bearing = np.arctan2(2 * (w * k + i * j), 1 - 2 * (j * j + k * k))
    dx, dy = x - delta.gap[0], y - delta.gap[1]
    da = angle(bearing - delta.turn)
    score = np.hypot(np.hypot(dx, dy), da * part.radius * 0.86)
    safe = (z < h * 0.5 + 0.005) & (i * i + j * j < 0.007)
    valid = np.all(np.abs(paths) < [0.545, 0.305], axis=-1)
    valid &= np.logical_and.accumulate(safe, axis=1) & (lengths[None, :] >= GAP)
    valid &= np.hypot(x, y) + np.abs(bearing) * part.radius > 0.001
    score[~valid] = np.inf
    skipped = 0
    for key in np.argsort(score, axis=None, kind="stable"):
        a, b = map(int, np.unravel_index(key, score.shape))
        if not np.isfinite(score[a, b]) or skipped >= 500:
            break
        stroke = Stroke(points[a], directions[a], b + 1)
        try:
            arm = select_arm(arms, stroke)
        except Blocked:
            skipped += 1
            continue
        result = Route(
            arm,
            stroke,
            float(score[a, b]),
            (float(dx[a, b]), float(dy[a, b]), float(da[a, b])),
        )
        return result, dict(
            candidates=len(sources),
            rollouts=int(score.size * count),
            unreachable=skipped,
            elapsed_ms=round((monotonic_ns() - begin) / 1e6, 4),
        )
    raise Uncertain("No reachable contact was stable in the preview")
