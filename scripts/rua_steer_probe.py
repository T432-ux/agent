"""Development check of a jaw-sized contact in a second physics engine.

Only reads public measurements. Rebuild a facsimile of the part and mark
from a saved public observation after the arms clear the camera. The head camera, material, the kinematic fixtures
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
from rua_span.actuator import opening
from rua_oblique.observe import AXES, ORIGIN, F
from rua_steer.controller import Controller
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
    shapes = []
    hulls = []
    for k in SIDES:
        for sign in (-1, 1):
            # Smooth approximation of the distal convex hull of the published X5 pads.
            name = f"{k}{'pos' if sign > 0 else 'neg'}"
            verts = []
            for x, inner, outer, depth in (
                (0.15757, 0.00040, 0.00194, 0.00500),
                (0.149, 0.00040, 0.00623, 0.00813),
                (0.141, 0.00059, 0.01027, 0.01104),
                (0.134, 0.003, 0.014, 0.0136),
            ):
                for y in (inner, outer):
                    for z in (-depth, depth):
                        verts.extend([x, sign * y, z - 0.00014])
            hulls.append(f'<mesh name="{name}" vertex="{" ".join(map(str, verts))}"/>')
            shapes.append(
                f'<body name="{name}" mocap="true"><geom type="mesh" mesh="{name}" friction="1.2 .002 .0001" rgba=".12 .12 .12 1"/></body>'
            )
    xml += (
        "".join(shapes) + "</worldbody><asset>" + "".join(hulls) + "</asset></mujoco>"
    )
    return mj.MjModel.from_xml_string(xml)


def trial(folder, mu, *, mode="original", rotate=0.0, shift=(0.0, 0.0)):
    from dataclasses import replace

    with (folder / "policy.jsonl").open() as f:
        rows = [json.loads(line) for line in f]
    obs = rows[0]
    tick = next(e["tick"] for r in rows for e in r["events"] if e["event"] == "measure")
    state = obs["state"]
    arms = [Arm.observe(k, state) for k in SIDES]
    with np.load(folder / f"rgb-{tick:04d}.npz") as initial:
        survey = read(initial["cam_head"])
    if rotate or any(shift):
        pose = replace(
            survey.pose,
            center=survey.pose.center + shift,
            yaw=angle(survey.pose.yaw + rotate),
        )
        survey = replace(survey, pose=pose)
    m = approximate(survey, mu)
    d = mj.MjData(m)

    def place(arm, i, q, grip):
        pos, r = arm.fk(q)
        off = opening(grip) * 0.5 - 0.000402
        rot = quat(r)
        for j, s in enumerate((-1, 1)):
            d.mocap_pos[i * 2 + j] = pos - [0.0, 0.0, TABLE] + s * off * r[:, 1]
            d.mocap_quat[i * 2 + j] = rot
        return [*pos, *rot]

    for i, a in enumerate(arms):
        place(a, i, a.home, 1.0)
    mj.mj_step(m, d, 20)
    proposals = []

    observations = []
    if mode == "original":
        active = Controller
    else:
        from rua_sight.controller import Controller as active

    class Bench(active):
        def picture(self, obs):
            renderer.update_scene(d, camera="head")
            return renderer.render()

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
                if e["event"] == "watch":
                    observations.append(
                        {k: v for k, v in e.items() if k != "elapsed_ms"}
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
        if mode != "original":
            robot.mode = mode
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
                    gripper = arm.side + "_ee_joint_state"
                    grip = (
                        state[gripper][0] + (a[gripper][0] - state[gripper][0]) * k / 20
                    )
                    pose = place(
                        arm, i, before + (a[name] - before) * (k / 20), float(grip)
                    )
                    if k == 20:
                        state[arm.side + "_ee_pose"] = pose
                mj.mj_step(m, d)
                rise = max(rise, d.qpos[2] - survey.pose.height * 0.5)
            state.update(a)
    offset = float(np.linalg.norm(d.qpos[:2] - survey.pad.shape.center))
    error = abs(float(angle(2 * np.arctan2(d.qpos[6], d.qpos[3]))))
    recovery = (
        {}
        if mode == "original"
        else dict(
            mode=mode,
            rotate=rotate,
            shift=list(shift),
            watch=observations,
            passed=bool(
                robot.terminal == "finished"
                and offset <= 0.007
                and degrees(error) <= 7
                and rise <= 0.010
            ),
            lifted=bool(rise > 0.010),
        )
    )
    return dict(
        **recovery,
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
    p.add_argument("--examples", type=int, nargs="+", default=list(range(6)))
    p.add_argument(
        "--mode",
        choices=("original", "record", "adjust", "withdraw", "outer", "bend"),
        default="original",
    )
    p.add_argument("--rotate", type=float, default=0.0)
    p.add_argument("--shift", type=float, nargs=2, default=[0.0, 0.0])
    a = p.parse_args()
    cv2.setNumThreads(1)
    for i in a.examples:
        for mu in a.friction:
            try:
                print(
                    json.dumps(
                        trial(
                            a.root / f"{i:03d}",
                            mu,
                            mode=a.mode,
                            rotate=a.rotate,
                            shift=a.shift,
                        )
                    ),
                    flush=True,
                )
            except Uncertain as e:
                print("Not reconstructed", i, e, flush=True)


if __name__ == "__main__":
    main()
