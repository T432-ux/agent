"""Private MuJoCo fixtures and task predicates. No calls from the planner to this module."""

from math import cos, sin, pi
import random

import mujoco as mj
import numpy as np

from world import HI, LO, Layout, World, scene

# Disjoint rectangles are given as offset, full width and full length, in mm.
CROSSBAR = ((-0.0, 30, 96, 28), (0, -13, 30, 58))
ANGLE = ((-26, 0, 29, 96), (14, -33, 51, 30))
SEAT = ((-36, 13, 24, 60), (36, 13, 24, 60), (0, -30, 96, 26))
STEPS = ((-21, 22, 66, 30), (19, -8, 66, 30), (35, -35, 34, 24))
SIDE = ((-25, 0, 35, 80), (15, 0, 45, 30), (43, 0, 11, 57))
UPPER = ((-28, 16, 32, 62), (13, 32, 50, 30), (-8, -30, 72, 30))
SHAPES = {
    "crossbar": CROSSBAR,
    "angle": ANGLE,
    "seat": SEAT,
    "steps": STEPS,
    "side": SIDE,
    "upper": UPPER,
}
COLORS = ((0.15, 0.72, 0.21), (0.87, 0.14, 0.09), (0.14, 0.30, 0.92), (0.90, 0.4, 0.06))
SPLITS = {"dev": ("crossbar", "angle"), "new": ("seat", "steps", "side", "upper")}


def cases(split):
    rng = random.Random({"dev": 8202, "new": 821773}[split])
    n = {"dev": 5, "new": 8}[split]
    for k in SPLITS[split]:
        for j in range(n):
            first = rng.uniform(-pi, pi)
            yaw = (0, 16, -25, 42, -74, 94, -128, 155)[j] * pi / 180
            length = rng.uniform(0.161, 0.188)
            slope = rng.uniform(-0.65, 0.65) + pi * (j % 2)
            dx, dy = length * cos(slope) / 2, length * sin(slope) / 2
            x, y = rng.uniform(-0.022, 0.022), rng.uniform(-0.022, 0.022)
            yield dict(
                name=f"{split}-{k}-{j}",
                shape=k,
                boxes=SHAPES[k],
                start=[x - dx, y - dy, first],
                goal=[x + dx, y + dy, first + yaw],
                height=rng.uniform(0.021, 0.035),
                colour=COLORS[rng.randrange(len(COLORS))],
                density=rng.uniform(460, 890),
                friction=rng.uniform(0.55, 1.24),
                grip=rng.uniform(0.85, 1.55),
            )


def centered(boxes):
    raw = np.array(boxes, dtype=float) * 0.001
    weights = raw[:, 2] * raw[:, 3]
    raw[:, :2] -= np.average(raw[:, :2], axis=0, weights=weights)
    return raw


def xml(case):
    def body(mark):
        x, y, a = case["goal" if mark else "start"]
        h = 0.00025 if mark else case["height"] / 2
        z = 0.00023 if mark else h + 0.00001
        color = (0.24, 0.25, 0.26) if mark else case["colour"]
        rgba = " ".join(map(str, color)) + " 1"
        props = (
            'contype="0" conaffinity="0"'
            if mark
            else f'friction="{case["friction"]} .002 .0002" density="{case["density"]}"'
        )
        name = "decal" if mark else "piece"
        geoms = [
            f'<geom pos="{cx} {cy} 0" size="{w / 2} {length / 2} {h}" rgba="{rgba}" {props}/>'
            for cx, cy, w, length in centered(case["boxes"])
        ]
        joint = "" if mark else "<freejoint/>"
        return f'<body name="{name}" pos="{x} {y} {z}" euler="0 0 {a}">{joint}{"".join(geoms)}</body>'

    m = scene(Layout((), ()))
    slot = '<body name="hand" gravcomp="1">'
    assert m.count(slot) == 1
    return m.replace(slot, body(True) + body(False) + slot).replace(
        'friction="2.1 .004 .0005"', f'friction="{case["grip"]} .004 .0005"'
    )


class Trial(World):
    def __init__(self, case):
        self.model = mj.MjModel.from_xml_string(xml(case))
        self.data = mj.MjData(self.model)
        self._renderer = None
        self._settle()

    def advance(self, target):
        target = np.asarray(target, dtype=float)
        if (
            target.shape != (7,)
            or not np.isfinite(target).all()
            or np.any(target < LO)
            or np.any(target > HI)
        ):
            raise ValueError("Invalid simulated setpoint")
        self.data.ctrl[:] = [*target, target[-1]]
        zs = []
        for _ in range(25):
            mj.mj_step(self.model, self.data)
            zs.append(float(self.data.qpos[2]))
        self.clock += 1
        return min(zs), max(zs)

    def state(self):
        q = self.data.qpos
        x, y, z = q[:3]
        m = np.empty(9)
        mj.mju_quat2Mat(m, q[3:7])
        m = m.reshape(3, 3)
        return [
            float(x),
            float(y),
            float(z),
            float(np.arctan2(m[1, 0], m[0, 0])),
            float(m[2, 2]),
        ]
