"""Evaluate the same controller with an approximate second engine.

The benchmark supplies only archived public robot measurements and one head
camera frame after moving aside. A supplied P selection isolates the effect of
the contact law from the language routing model.
"""

from dataclasses import replace
from hashlib import sha256
import json
from math import degrees, hypot
from pathlib import Path
from tempfile import TemporaryDirectory

import cv2
import mujoco as mj
import numpy as np

from rua_steer_probe import approximate, quat
from rua_dojo.arm import Arm, SIDES, TABLE
from rua_dojo.agent import serial
from rua_dojo.protocol import digest
from rua_glide.camera import read
from rua_slide.geometry import angle
from rua_span.actuator import opening
from .controller import Controller


def capture(folder):
    with (folder / "policy.jsonl").open() as f:
        rows = [json.loads(s) for s in f]
    tick = next(
        e["tick"] for row in rows for e in row["events"] if e["event"] == "measure"
    )
    with np.load(folder / f"rgb-{tick:04d}.npz", allow_pickle=False) as raw:
        rgb = raw["cam_head"]
        assert sha256(rgb.tobytes()).hexdigest() == rows[tick]["images"]["cam_head"]
    return rows[0], read(rgb), tick, rows[tick]["images"]["cam_head"]


def trial(root, case, mode):
    cv2.setNumThreads(1)
    folder = root / case["layout"]
    first, survey, tick, source = capture(folder)
    state = first["state"]
    state_hash = digest(state)
    arms = [Arm.observe(k, state) for k in SIDES]
    if case["rotate"] or any(case["shift"]):
        pose = replace(
            survey.pose,
            center=survey.pose.center + case["shift"],
            yaw=angle(survey.pose.yaw + case["rotate"]),
        )
        survey = replace(survey, pose=pose)
    m = approximate(survey, case["mu"])
    data = mj.MjData(m)

    offset = case.get("offset_mm", 0.0) / 1000.0

    def place(arm, i, q, grip):
        pos, r = arm.fk(q)
        off = opening(grip) * 0.5 - 0.000402
        rot = quat(r)
        for j, sign in enumerate((-1, 1)):
            # A fixed mounting shift relative to the nominal pose. The controller
            # only receives the flange pose, including in the offset conditions.
            data.mocap_pos[i * 2 + j] = (
                pos - [0, 0, TABLE] + sign * off * r[:, 1] + offset * r[:, 2]
            )
            data.mocap_quat[i * 2 + j] = rot
        return [*pos, *rot]

    for i, arm in enumerate(arms):
        place(arm, i, arm.home, 1.0)
    mj.mj_step(m, data, 20)
    events = []

    class Bench(Controller):
        def picture(self, obs):
            renderer.update_scene(data, camera="head")
            return renderer.render()

        def sample(self, obs):
            pass

        def measure(self, obs, reference):
            obs["vision"]["cam_head"]["color"] = self.picture(obs)
            return super().measure(obs, reference)

        def record(self, row):
            for item in row["events"]:
                key = item["event"]
                if key == "reason":
                    self.reason = item["reason"]
                if key in ("trim_watch", "trim_path", "measure", "propose"):
                    fields = dict(item)
                    if key == "propose":
                        fields.pop("path")
                    fields.pop("elapsed_ms", None)
                    events.append(fields)

    rise = 0.0
    with TemporaryDirectory() as tmp, mj.Renderer(m, 480, 640) as renderer:
        robot = Bench("27b", Path(tmp), select=lambda *_: dict(text="P"))
        robot.mode = mode
        robot.reason = "budget"
        for _ in range(601):
            action = robot.step(
                dict(
                    state=state,
                    instruction=first["instruction"],
                    vision={"cam_head": {"color": np.zeros((1, 1, 3), np.uint8)}},
                )
            )
            if action is None:
                break
            for k in range(1, 21):
                for i, arm in enumerate(arms):
                    name = arm.side + "_arm_joint_state"
                    initial = np.asarray(state[name])
                    gripper = arm.side + "_ee_joint_state"
                    grip = (
                        state[gripper][0]
                        + (action[gripper][0] - state[gripper][0]) * k / 20
                    )
                    pose = place(
                        arm,
                        i,
                        initial + (action[name] - initial) * (k / 20),
                        float(grip),
                    )
                    if k == 20:
                        state[arm.side + "_ee_pose"] = pose
                mj.mj_step(m, data)
                rise = max(rise, data.qpos[2] - survey.pose.height * 0.5)
            state.update(action)
    gap = float(np.linalg.norm(data.qpos[:2] - survey.pad.shape.center))
    turn = float(angle(2 * np.arctan2(data.qpos[6], data.qpos[3])))
    return json.loads(
        json.dumps(
            dict(
                case=case,
                mode=mode,
                source=source,
                source_tick=tick,
                initial_state=state_hash,
                steps=robot.t,
                status=robot.terminal,
                reason=robot.reason if robot.terminal != "finished" else "",
                rise_mm=1000 * rise,
                gap_mm=1000 * gap,
                degrees=degrees(turn),
                events=events,
                predictions=[
                    [round(hypot(*v["gap"]) * 1000, 1), round(degrees(v["turn"]), 1)]
                    for v in events
                    if v["event"] == "measure"
                ],
            ),
            default=serial,
            allow_nan=False,
        )
    )
