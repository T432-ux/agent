"""Development check of a jaw-sized contact in a second physics engine.

Only reads public measurements. Rebuild a facsimile of the part and mark
from a clean photograph. The head camera, material, the kinematic fixtures
and the solver below are simulated. This is not a benchmark episode.
"""

from pathlib import Path
from tempfile import TemporaryDirectory
import json
import argparse
from math import atan, degrees, hypot

import numpy as np
import mujoco as mj
import cv2

from rua_dojo.arm import Arm, SIDES, TABLE
from rua_dojo.agent import serial
from rua_glide.camera import read
from rua_glide.route import GRIP
from rua_oblique.observe import AXES, ORIGIN, F
from rua_glide.controller import Controller
from rua_slide.geometry import rectangles, angle, Uncertain


def quat(matrix):
    q = np.empty(4)
    mj.mju_mat2Quat(q, np.ascontiguousarray(matrix).ravel())
    return q


def approximate(f, mu):
    axis, boxes = rectangles(f.pad.shape)
    h = f.pose.height / 2
    bodies = []
    for mark in [True, False]:
        p = f.pad.shape.center if mark else f.pose.center
        z = 0.00005 if mark else h
        a = 0 if mark else f.pose.yaw
        props = (
            'contype="0" conaffinity="0" rgba=".40 .39 .41 1"'
            if mark
            else f'density="700" friction="{mu} .003 .0001" rgba=".98 .12 .27 1"'
        )
        shapes = "".join(
            f'<geom type="box" size="{w} {length} {z}" pos="{x} {y} 0" euler="0 0 {axis}" {props}/>'
            for (x, y), w, length in boxes
        )
        link = "" if mark else "<freejoint/>"
        bodies.append(
            f'<body pos="{p[0]} {p[1]} {z + 0.00001}" euler="0 0 {a}">{link}{shapes}</body>'
        )
    q = quat(AXES @ np.diag([1.0, -1.0, -1.0]))
    units = " ".join(map(str, ORIGIN))
    camera = " ".join(map(str, q))
    xml = f"""<mujoco><compiler angle="radian"/>
    <option timestep=".002" integrator="implicitfast" iterations="32" cone="elliptic"/>
    <visual><global offwidth="640" offheight="480"/><quality offsamples="4"/></visual>
    <default><geom solref=".006 1" solimp=".97 .99 .0004"/></default>
    <worldbody>
    <geom type="plane" size="1 1 .01" rgba=".58 .32 .19 1" friction=".58 .002 .0001"/>
    <camera name="head" pos="{units}" quat="{camera}" fovy="{degrees(2 * atan(240 / F))}"/>
    <light pos="0 0 1.5" dir="0 0 -1" diffuse=".6 .6 .6" castshadow="false"/>
    {"".join(bodies)}"""
    for k in SIDES:
        xml += f'<body name="{k}" mocap="true">'
        for sign in (-1, 1):
            xml += f'<geom type="box" pos=".1494 {(0.00185 + 0.044 * GRIP) * sign} 0" size=".0081 .0015 .00505" friction="1.2 .002 .0001" rgba=".12 .12 .12 1"/>'
        xml += "</body>"
    return mj.MjModel.from_xml_string(xml + "</worldbody></mujoco>")


def trial(folder, mu):
    with (folder / "policy.jsonl").open() as f:
        obs = json.loads(next(f))
    state = obs["state"]
    arms = [Arm.observe(k, state) for k in SIDES]
    with np.load(folder / "rgb-0000.npz") as initial:
        survey = read(initial["cam_head"])
    m = approximate(survey, mu)
    d = mj.MjData(m)

    def place(arm, i, q):
        pos, r = arm.fk(q)
        d.mocap_pos[i] = pos - [0.0, 0.0, TABLE]
        d.mocap_quat[i] = quat(r)
        return [*pos, *d.mocap_quat[i]]

    for i, a in enumerate(arms):
        place(a, i, a.home)
    mj.mj_step(m, d, 20)
    proposals = []

    class Bench(Controller):
        def record(self, row):
            json.dumps(row, allow_nan=False, default=serial)
            for e in row["events"]:
                if e["event"] == "measure":
                    proposals.append(
                        [
                            round(hypot(*e["gap"]) * 1000, 1),
                            round(degrees(e["turn"]), 1),
                        ]
                    )
                if e["event"] == "reason":
                    self.reason = e["reason"]

        def sample(self, obs):
            pass

        def measure(self, obs, reference):
            renderer.update_scene(d, camera="head")
            obs["vision"]["cam_head"]["color"] = renderer.render()
            return super().measure(obs, reference)

    rise = 0.0
    with TemporaryDirectory() as tmp, mj.Renderer(m, 480, 640) as renderer:
        robot = Bench("27b", Path(tmp), select=lambda *_: dict(text="P"))
        robot.reason = "budget"
        for t in range(601):
            a = robot.step(
                dict(
                    state=state,
                    instruction=obs["instruction"],
                    vision={"cam_head": {"color": np.zeros((1, 1, 3), np.uint8)}},
                )
            )
            if a is None:
                break
            for k in range(1, 21):
                for i, arm in enumerate(arms):
                    name = arm.side + "_arm_joint_state"
                    before = np.asarray(state[name])
                    pose = place(arm, i, before + (a[name] - before) * (k / 20))
                    if k == 20:
                        state[arm.side + "_ee_pose"] = pose
                mj.mj_step(m, d)
                rise = max(rise, d.qpos[2] - survey.pose.height * 0.5)
            state.update(a)
    return dict(
        layout=folder.name,
        mu=mu,
        steps=robot.t,
        status=robot.terminal,
        reason=robot.reason if robot.terminal != "finished" else "",
        rise=round(rise * 1000, 1),
        residual=proposals,
        gap=round(1000 * np.linalg.norm(d.qpos[:2] - survey.pad.shape.center), 2),
        turn=round(degrees(angle(2 * np.arctan2(d.qpos[6], d.qpos[3]))), 2),
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", required=True, type=Path)
    p.add_argument("--friction", type=float, nargs="+", default=[0.92])
    p.add_argument("--examples", type=int, nargs="+", default=[0, 4, 5])
    a = p.parse_args()
    cv2.setNumThreads(1)
    for i in a.examples:
        for mu in a.friction:
            try:
                print(json.dumps(trial(a.root / f"{i:03d}", mu)), flush=True)
            except Uncertain as e:
                print("Not reconstructed", i, e, flush=True)


if __name__ == "__main__":
    main()
