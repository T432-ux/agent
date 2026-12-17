"""Private, simulation-only apparatus for the relative-placement experiment.

Public observations are the same encoder and calibrated cameras as the stream
console. A lateral disturbance applies a force for a short interval. It never
writes a part position or attaches a part to the hand.
"""

from math import cos, sin, pi
import xml.etree.ElementTree as ET
import mujoco as mj
import numpy as np
from world import World, Item, Layout, scene, vector, HI, LO


def model(layout):
    shadow = Layout(
        tuple(
            Item(
                item.color,
                item.xy,
                item.half,
                item.yaw,
                "box" if item.shape == "octagon" else item.shape,
            )
            for item in layout.pieces
        ),
        (),
    )
    doc = ET.fromstring(scene(shadow))
    tip = ET.SubElement(
        doc.find("worldbody"), "body", name="pusher", mocap="true", pos="0 0 -.14"
    )
    ET.SubElement(
        tip,
        "geom",
        type="cylinder",
        size=".006 .006",
        rgba=".30 .32 .31 1",
        friction=".8 .002 .0001",
    )
    assets = ET.SubElement(doc, "asset")
    for i, part in enumerate(layout.pieces):
        if part.shape != "octagon":
            continue
        x, y, h = part.half
        vertices = [
            v
            for z in (-h, h)
            for k in range(8)
            for v in (
                x * cos((2 * k + 1) * pi / 8) / cos(pi / 8),
                y * sin((2 * k + 1) * pi / 8) / cos(pi / 8),
                z,
            )
        ]
        name = f"shape{i}"
        ET.SubElement(assets, "mesh", name=name, vertex=vector(vertices))
        geom = doc.find(f"./worldbody/body[@name='part{i}']/geom")
        geom.attrib.pop("size")
        geom.set("type", "mesh")
        geom.set("mesh", name)
    return mj.MjModel.from_xml_string(ET.tostring(doc, encoding="unicode"))


class Apparatus(World):
    def __init__(self, layout):
        self.layout = layout
        self.model = model(layout)
        self.data = mj.MjData(self.model)
        self._renderer = None
        self.slide = None
        self.parked = self.data.mocap_pos[0].copy()
        self._settle()

    def touch(self, index, vector):
        if self.slide is not None:
            raise RuntimeError("Already touching")
        axis = np.array(vector) / np.linalg.norm(vector)
        initial = self.truth()[index, :2]
        self.slide = (initial.copy(), axis, 0)

    def advance(self, target, stimulus=None):
        if self.slide is not None:
            assert stimulus is None
            target = np.asarray(target, dtype=float)
            if (
                target.shape != (7,)
                or not np.isfinite(target).all()
                or np.any(target < LO)
                or np.any(target > HI)
            ):
                raise ValueError("Invalid simulated setpoint")
            self.data.ctrl[:] = [*target, target[-1]]
            start, axis, step = self.slide
            for _ in range(25):
                step += 1
                distance = (
                    -0.046
                    + 0.058 * min(1, step / 150)
                    - 0.015 * max(0, step - 150) / 25
                )
                self.data.mocap_pos[0] = np.r_[start + distance * axis, 0.008]
                mj.mj_step(self.model, self.data)
            self.clock += 1
            self.slide = (start, axis, step)
            if step == 175:
                self.slide = None
                self.data.mocap_pos[0] = self.parked
                mj.mj_forward(self.model, self.data)
            return
        if stimulus is not None:
            index, force = stimulus
            assert 0 <= index < len(self.layout.pieces)
            assert len(force) == 2 and 0 < np.linalg.norm(force) <= 1.1
            body = self.model.body(f"part{index}").id
            self.data.xfrc_applied[body, :2] = force
        try:
            super().step(target)
        finally:
            self.data.xfrc_applied[:] = 0
