"""Explore contact points against a disposable approximation built from the camera."""

from dataclasses import dataclass
from math import pi, atan2
import time

import mujoco as mj
from mujoco.rollout import rollout
import numpy as np

from rua_slide.geometry import Uncertain, angle, rectangles, rotation

OPENING = 0.008
WIDTH = 0.016
DEPTH = 0.014
GAP = 0.015
STEP = 0.005
FREQUENCY = 20


@dataclass(frozen=True)
class Stroke:
    start: np.ndarray
    unit: np.ndarray
    ticks: int

    @property
    def yaw(self):
        return angle(atan2(self.unit[1], self.unit[0]), pi)

    @property
    def end(self):
        return self.start + self.unit * STEP * self.ticks

    def valid(self):
        return bool(np.all(np.abs([self.start, self.end]) < np.array([0.274, 0.207])))


def approach(part, direction, lateral):
    """Find the first visible point that would touch the closed finger face."""
    d = np.asarray(direction)
    n = np.array([-d[1], d[0]])
    band = np.abs(part.edge @ n - lateral) < WIDTH + 0.002
    if not np.any(band):
        raise Uncertain("No material on requested line")
    x = (part.edge[band] @ d).min() - DEPTH - GAP
    return part.center + d * x + n * lateral


def center(part, alignment):
    d = alignment.gap
    length = np.linalg.norm(d)
    if length < 0.001:
        raise Uncertain("No translation remaining")
    unit = d / length
    stroke = Stroke(approach(part, unit, 0), unit, int(np.ceil((GAP + length) / STEP)))
    if not stroke.valid():
        raise Uncertain("Insufficient clearance")
    return stroke, dict()


def surrogate(part, height):
    """The proxy has its own assumed material, damping, hand and solver."""
    a, boxes = rectangles(part)
    h = np.clip(height / 2, 0.009, 0.022)
    pieces = "".join(
        f'<geom type="box" pos="{x} {y} 0" size="{w} {length} {h}" euler="0 0 {a}"/>'
        for (x, y), w, length in boxes
    )
    scene = f"""
    <mujoco>
      <compiler angle="radian"/>
      <option integrator="implicitfast" timestep=".005" cone="elliptic" iterations="14"/>
      <default><geom solref=".012 1" friction=".9 .003 .0001" density="650"/></default>
      <worldbody>
        <geom type="plane" size="1 1 .01"/>
        <body pos="0 0 {h}">
          <freejoint/>{pieces}
        </body>
        <body pos="0 0 .024" gravcomp="1">
          <joint type="slide" axis="1 0 0" name="x"/>
          <joint type="slide" axis="0 1 0" name="y"/>
          <joint type="hinge" axis="0 0 1" name="yaw" armature=".002"/>
          <geom type="box" size="{DEPTH} {WIDTH} .020" mass=".4" friction="1.25 .002 .0002"/>
        </body>
      </worldbody>
      <actuator>
        <position joint="x" kp="1750" kv="52"/>
        <position joint="y" kp="1750" kv="52"/>
        <position joint="yaw" kp="23" kv=".56"/>
      </actuator>
    </mujoco>"""
    return mj.MjModel.from_xml_string(scene)


def candidates(part, alignment):
    bearing = atan2(alignment.gap[1], alignment.gap[0])
    axis, _ = rectangles(part)
    long = np.linalg.norm(alignment.gap) > 0.07
    headings = [
        bearing + k * pi / 12 for k in ((0, -1, 1, -2, 2) if long else range(-6, 6))
    ]
    headings.extend(axis + k * pi / 2 for k in range(4))
    seen = []
    for theta in headings:
        if any(abs(angle(theta - a)) < 0.065 for a in seen):
            continue
        seen.append(theta)
        unit = rotation(theta)[:, 0]
        extent = part.edge @ np.array([-unit[1], unit[0]])
        for r in np.linspace(0.07, 0.93, 7):
            lateral = extent.min() * (1 - r) + extent.max() * r
            start = approach(part, unit, lateral)
            if np.any(np.abs(start) > [0.274, 0.207]):
                continue
            yield Stroke(start, unit, 0)


def model_based(part, alignment, height):
    t0 = time.monotonic_ns()
    m = surrogate(part, height)
    data = [mj.MjData(m) for _ in range(4)]
    source = list(candidates(part, alignment))
    if not source:
        raise Uncertain("No accessible pushing surface")
    steps = min(
        42,
        int(
            np.ceil(
                (
                    GAP
                    + 0.024
                    + np.linalg.norm(alignment.gap)
                    + 0.05 * abs(alignment.turn)
                )
                / STEP
            )
        ),
    )
    distance = np.arange(1, steps + 1) * STEP
    starts = np.array([x.start for x in source]) - part.center
    units = np.array([x.unit for x in source])
    yaw = np.array([x.yaw for x in source])
    path = starts[:, None, :] + distance[None, :, None] * units[:, None, :]
    command = np.empty((len(source), steps, 3))
    command[:, :, :2] = path
    command[:, :, 2] = yaw[:, None]
    count = round(1 / (m.opt.timestep * FREQUENCY))
    initial = np.zeros((len(source), 1 + m.nq + m.nv))
    initial[:, 1 : m.nq + 1] = m.qpos0
    initial[:, 8:10] = starts
    initial[:, 10] = yaw
    states, _ = rollout(m, data, initial, np.repeat(command, count, axis=1))
    q = states[:, count - 1 :: count, :]
    x, y, z, w, i, j, k = q[:, :, 1:8].transpose(2, 0, 1)
    orientation = np.arctan2(2 * (w * k + i * j), 1 - 2 * (j**2 + k**2))
    dx = x - alignment.gap[0]
    dy = y - alignment.gap[1]
    error = angle(orientation - alignment.turn)
    score = np.hypot(np.hypot(dx, dy), error * part.radius * 0.74)
    valid = np.all(np.abs(path + part.center) < [0.274, 0.207], axis=-1)
    valid &= (
        (z < height / 2 + 0.006) & (i * i + j * j < 0.008) & (distance[None, :] >= GAP)
    )
    score[~valid] = np.inf
    ci, tick = np.unravel_index(score.argmin(), score.shape)
    if not np.isfinite(score[ci, tick]):
        raise Uncertain("No stable push in the measured workspace")
    s = source[ci]
    result = Stroke(s.start, s.unit, int(tick) + 1)
    if not result.valid():
        raise Uncertain("Invalid contact plan")
    return result, dict(
        candidates=len(source),
        local_steps=int(q.shape[0] * q.shape[1] * count),
        simulation_ms=round((time.monotonic_ns() - t0) / 1e6, 3),
        predicted=[float(dx[ci, tick]), float(dy[ci, tick]), float(error[ci, tick])],
    )
