"""Small local manipulation environment. Only this module can access scene state and score.

The Cartesian slide model has six position actuators plus a pair of opposed fingers.
Free objects are moved by contact. Scripted disturbances are logged separately.
"""

from dataclasses import asdict, dataclass
from math import pi

import mujoco as mj
import numpy as np

HZ = 20
STEP = 1 / HZ
WIDTH, HEIGHT = 480, 360
HOME = (0.0, -0.212, 0.155, 0.0, 0.0, 0.0, 0.052)
LO = (-0.31, -0.238, 0.019, -pi / 6, -pi / 6, -pi / 2, 0.007)
HI = (0.31, 0.238, 0.23, pi / 6, pi / 6, pi / 2, 0.054)
PALETTE = {
    "red": (0.88, 0.055, 0.06),
    "blue": (0.025, 0.22, 0.9),
    "green": (0.035, 0.66, 0.2),
    "yellow": (1.0, 0.80, 0.025),
    "orange": (1.0, 0.34, 0.025),
    "purple": (0.53, 0.08, 0.85),
    "pink": (0.99, 0.15, 0.54),
    "cyan": (0.015, 0.78, 0.9),
}
POCKET = (0.075, 0.058)
FLOOR = 0.005


@dataclass(frozen=True)
class Item:
    color: str
    xy: tuple
    half: tuple = (0.022, 0.024, 0.022)
    yaw: float = 0.0
    shape: str = "box"


@dataclass(frozen=True)
class Layout:
    pieces: tuple[Item, ...]
    trays: tuple[Item, ...]

    def describe(self):
        return asdict(self)

    @classmethod
    def parse(cls, data):
        return cls(*(tuple(Item(**p) for p in data[k]) for k in ("pieces", "trays")))


def vector(values):
    return " ".join(map(str, values))


def scene(layout):
    bodies = []
    for i, p in enumerate(layout.pieces):
        if p.shape not in ("box", "cylinder"):
            raise ValueError("Unknown simulated geometry")
        size = p.half if p.shape == "box" else (p.half[0], p.half[2])
        bodies.append(f"""
        <body name="part{i}" pos="{vector(p.xy)} {p.half[2] + 0.0001}" euler="0 0 {p.yaw}">
            <freejoint/>
            <geom type="{p.shape}" size="{vector(size)}" mass="0.035" rgba="{vector(PALETTE[p.color])} 1"/>
        </body>""")
    a, b = POCKET
    for i, tray in enumerate(layout.trays):
        parts = []
        for sign in (-1, 1):
            parts.append(
                f'<geom pos="{(a + 0.004) * sign} 0 .013" size=".004 {b + 0.008} .013"/>'
            )
            parts.append(
                f'<geom pos="0 {(b + 0.004) * sign} .013" size="{a} .004 .013"/>'
            )
        bodies.append(f"""
        <body name="tray{i}" pos="{vector(tray.xy)} 0">
            <geom size="{a} {b} {FLOOR / 2}" pos="0 0 {FLOOR / 2}" rgba="{vector(PALETTE[tray.color])} 1"/>
            {"".join(parts)}
        </body>""")
    joints, actuators = [], []
    for i, key in enumerate(("x", "y", "z", "roll", "pitch", "yaw")):
        axis = "100", "010", "001"
        orient = i >= 3
        kp, kv = (20, 0.5) if orient else (1700, 53)
        kind = "hinge" if orient else "slide"
        span = f"{LO[i]} {HI[i]}"
        joints.append(
            f'<joint name="{key}" type="{kind}" axis="{vector(axis[i % 3])}" range="{span}"/>'
        )
        actuators.append(
            f'<position joint="{key}" kp="{kp}" kv="{kv}" ctrlrange="{span}"/>'
        )
    fingers = []
    for key, sign in (("left", -1), ("right", 1)):
        fingers.append(f"""
        <body name="{key}" gravcomp="1">
            <joint name="{key}" type="slide" axis="{sign} 0 0" range=".007 .054" damping="1.1"/>
            <geom size=".006 .016 .025" pos="0 0 .006" mass=".023" rgba=".14 .16 .19 1"
                condim="4" friction="2.1 .004 .0005" priority="1" solref=".005 1"/>
            <geom size=".004 .011 .022" pos="0 0 .049" mass=".012" rgba=".68 .70 .72 1"/>
        </body>""")
        actuators.append(
            f'<position joint="{key}" kp="320" kv="4" ctrlrange=".007 .054" forcerange="-5 5"/>'
        )
    return f"""
    <mujoco model="local_table">
      <compiler angle="radian" autolimits="true"/>
      <option timestep=".002" integrator="implicitfast" cone="elliptic" impratio="8" iterations="40"/>
      <visual>
        <global offwidth="{WIDTH}" offheight="{HEIGHT}"/>
        <quality offsamples="2" shadowsize="1024"/>
        <headlight ambient=".38 .38 .38" diffuse=".52 .52 .52" specular=".1 .1 .1"/>
      </visual>
      <default>
        <geom type="box" rgba=".27 .30 .35 1" friction="1.1 .003 .0001" solref=".006 1"/>
        <joint armature=".001"/>
      </default>
      <worldbody>
        <light pos="-.35 -.3 .95" dir=".35 .23 -1" diffuse=".43 .42 .4" specular=".08 .08 .08"/>
        <camera name="overhead" pos="0 0 .96" fovy="38"/>
        <camera name="front" pos=".32 -.78 .48" xyaxes=".78 .32 0 -.1536 .3744 .7108" fovy="40"/>
        <geom name="table" size=".44 .335 .02" pos="0 0 -.02" rgba=".68 .70 .73 1"/>
        {"".join(bodies)}
        <body name="hand" gravcomp="1">
            {"".join(joints)}
            <geom size=".065 .019 .014" pos="0 0 .085" mass=".22" rgba=".20 .23 .27 1"/>
            <geom type="cylinder" size=".023 .02" pos="0 0 .115" mass=".12" rgba=".56 .59 .64 1"/>
            <camera name="wrist" pos="0 -.073 .11" xyaxes="1 0 0 0 .11 .073" fovy="75"/>
            {"".join(fingers)}
        </body>
      </worldbody>
      <actuator>{"".join(actuators)}</actuator>
    </mujoco>"""


class World:
    """Own physics, cameras and private state. Return only calibrated measurements to the agent."""

    def __init__(self, layout):
        self.layout = layout
        self.model = mj.MjModel.from_xml_string(scene(layout))
        self.data = mj.MjData(self.model)
        self._renderer = None
        self._settle()

    def _settle(self):
        self.clock = 0
        self.data.qpos[-8:] = [*HOME, HOME[-1]]
        self.data.ctrl[:] = self.data.qpos[-8:]
        mj.mj_forward(self.model, self.data)
        for _ in range(6):
            self.step(HOME)
        self.clock = 0

    def synchronize(self):
        """End the pre-instruction demonstration at the same clock and state in both worlds.

        Fresh data also resets impulses, free-body spin and solver warm starts.
        Only the history fixture uses this, before the first request or action.
        """
        tick = self.clock
        self.data = mj.MjData(self.model)
        self._settle()
        for _ in range(tick):
            self.step(HOME)

    def __enter__(self):
        return self

    def __exit__(self, *unused):
        if self._renderer:
            self._renderer.close()

    def step(self, target):
        target = np.asarray(target, dtype=float)
        if (
            target.shape != (7,)
            or not np.isfinite(target).all()
            or np.any(target < LO)
            or np.any(target > HI)
        ):
            raise ValueError("Invalid simulated setpoint")
        self.data.ctrl[:] = [*target, target[-1]]
        mj.mj_step(self.model, self.data, nstep=25)
        self.clock += 1

    def read(self):
        """Six axis encoders plus mean finger offset from centre, in metres and radians."""
        q = self.data.qpos
        return np.r_[q[-8:-2], q[-2:].mean()]

    def view(self, camera="overhead", depth=True):
        if camera not in ("wrist", "overhead", "front"):
            raise ValueError(camera)
        if self._renderer is None:
            self._renderer = mj.Renderer(self.model, height=HEIGHT, width=WIDTH)
        render = self._renderer
        render.update_scene(self.data, camera=camera)
        rgb = render.render()
        if not depth:
            return rgb
        render.enable_depth_rendering()
        try:
            z = render.render()
        finally:
            render.disable_depth_rendering()
        cam = self.data.camera(camera)
        pose = np.eye(4)
        pose[:3, 3] = cam.xpos
        pose[:3, :3] = cam.xmat.reshape(3, 3) @ np.diag([1, -1, -1])
        focal = HEIGHT / (2 * np.tan(np.deg2rad(self.model.camera(camera).fovy[0]) / 2))
        k = np.array([[focal, 0, WIDTH / 2], [0, focal, HEIGHT / 2], [0, 0, 1]])
        return rgb, z, k, pose

    def intervention(self, index, xy):
        """External contact fixture. Never called by the policy or a motion command."""
        if not 0 <= index < len(self.layout.pieces):
            raise ValueError(index)
        data = self.data
        data.qpos[7 * index : 7 * index + 2] = xy
        data.qvel[6 * index : 6 * index + 6] = 0.0
        mj.mj_forward(self.model, data)

    def truth(self):
        return self.data.qpos[:-8].reshape(-1, 7).copy()
