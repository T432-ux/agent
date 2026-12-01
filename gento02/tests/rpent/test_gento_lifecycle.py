# Copyright 2026 The RPent Authors.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Actual RPent tools and shared JSONL subprocess using offline robot IO."""

import os
import subprocess
import threading
import time
from argparse import ArgumentParser
from pathlib import Path

import pytest

from rpent.dashboard.events import NullDashboardEventSink
from rpent.robots.base import enumerate_robots, get_robot_spec, get_toolkit

ROOT = Path(__file__).resolve().parents[2]


def build(tmp_path, monkeypatch, backend="gento-control"):
    original = subprocess.Popen

    def launch(command, **kwargs):
        command = list(command)
        index = command.index("-m")
        assert command[index + 1] == "gpt_g1"
        command[index : index + 2] = ["-c", "from fake_gento_cli import serve; serve()"]
        kwargs["env"]["PYTHONPATH"] += os.pathsep + os.pathsep.join(
            [str(ROOT), str(ROOT / "tests")]
        )
        return original(command, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", launch)
    spec = get_robot_spec("gento")
    parser = ArgumentParser()
    parser.add_argument("--output-dir", default=str(tmp_path))
    spec.add_cli_args(parser, False)
    args = parser.parse_args(["--gento-backend", backend])
    config = spec.parse_config(args)
    spec.prepare_memory(args, config)
    daemons, kwargs = spec.init_runtime(args, tmp_path, NullDashboardEventSink(), None)
    toolkit = get_toolkit(
        "gento",
        runtime_kwargs=kwargs,
        dashboard_events=NullDashboardEventSink(),
        config=config,
    )
    return toolkit, kwargs["client"], daemons


def close(toolkit, client, daemons):
    toolkit.close()
    for daemon in daemons:
        daemon.stop()
    assert client.process.poll() == 0
    assert not client._reader.is_alive()


def test_registry_default_and_prompt():
    assert {"g1", "gento"}.issubset(enumerate_robots())
    spec = get_robot_spec("gento")
    parser = ArgumentParser()
    spec.add_cli_args(parser, False)
    args = parser.parse_args([])
    assert args.gento_backend == "gento-readonly"
    assert args.gento_project == ROOT.parent
    prompt = spec.prompts.render("system", variables={})
    for name in ("move_arm_joints", "get_arm_pose", "gento-control", "joint_executor"):
        assert name in prompt
    assert (
        spec.prompts.render("user", variables={"instruction": "Read joints"}).strip()
        == "Read joints"
    )


def test_geometry_and_gripper_assessment_keep_physical_scope(tmp_path, monkeypatch):
    toolkit, client, daemons = build(tmp_path, monkeypatch, "gento-readonly")
    try:
        status = toolkit.execute_tool("geometry_status", {})
        assert not status.is_error, status.data
        assert not status.data["visual_manipulation_ready"]
        result = toolkit.execute_tool(
            "assess_gripper_state", {"side": "left", "target_normalized": 1.0}
        )
        assert not result.is_error, result.data
        assert result.data["within_motor_tolerance"]
        assert result.data["width_m"] is None
        assert not result.data["contact_verified"]
        assert not result.data["object_task_success_verified"]
        assert not toolkit.solved()
        bad = toolkit.execute_tool(
            "localize_rgbd_pixel", {"capture_id": "unknown", "pixel_uv": [1, 1]}
        )
        assert bad.is_error
    finally:
        close(toolkit, client, daemons)


def test_real_cli_and_joint_episode(tmp_path, monkeypatch):
    toolkit, client, daemons = build(tmp_path, monkeypatch)
    try:
        assert toolkit.execute_tool(
            "finish", {"status": "success", "summary": "invented"}
        ).is_error
        pose = toolkit.execute_tool("get_arm_pose", {"side": "left"})
        assert not pose.is_error, pose.data
        assert pose.data["link"] == "left_tool"
        target = pose.data["joint_positions_rad"]
        target[-1] += 0.005
        result = toolkit.execute_tool(
            "move_arm_joints",
            {
                "side": "left",
                "joint_positions_rad": target,
                "duration_s": 0.8,
            },
        )
        assert not result.is_error, result.data
        assert result.data["task"]["status"] == "completed"
        assert result.data["joint_goal_verified"]
        assert not result.data["object_task_success_verified"]
        assert not toolkit.solved()
        finish = toolkit.execute_tool(
            "finish",
            {
                "status": "success",
                "summary": "Measured joint target reached",
            },
        )
        assert not finish.is_error, finish.data
        assert finish.data["_finish"]
        execution_id = result.data["task"]["execution_id"]
        episode = toolkit.state.load(execution_id + ".json", step=None)
        assert episode["schema_version"] == "gento-actuator-episode-v1"
        assert (tmp_path / "states.json").exists()
    finally:
        close(toolkit, client, daemons)


def test_readonly_and_invalid_arguments(tmp_path, monkeypatch):
    toolkit, client, daemons = build(tmp_path, monkeypatch, "gento-readonly")
    try:
        assert not client.ready["can_command"]
        assert toolkit.execute_tool(
            "move_arm_joints",
            {
                "side": "left",
                "joint_positions_rad": [0.0] * 7,
            },
        ).is_error
        assert toolkit.execute_tool("get_arm_pose", {"side": "invalid"}).is_error
        assert toolkit.execute_tool(
            "set_gripper", {"side": "left", "target_normalized": 0.95}
        ).is_error
        assert not toolkit.execute_tool("observe_scene", {}).is_error
        finish = toolkit.execute_tool(
            "finish",
            {
                "status": "success",
                "summary": "Observed",
                "assessment": "agent_observation",
            },
        )
        assert not finish.is_error
        assert not finish.data["object_task_success_verified"]
        assert not finish.data["joint_goal_verified"]
    finally:
        close(toolkit, client, daemons)


def test_session_cancel_drains_robot_stop_and_saves_episode(tmp_path, monkeypatch):
    toolkit, client, daemons = build(tmp_path, monkeypatch)
    result = []
    thread = threading.Thread(
        target=lambda: result.append(
            toolkit.execute_tool(
                "move_arm_joints",
                {"side": "left", "joint_positions_rad": [0.0] * 7, "duration_s": 3.0},
            )
        )
    )
    try:
        thread.start()
        deadline = time.monotonic() + 5
        while not any(e["kind"] == "command_sent" for e in list(client.events)):
            assert time.monotonic() < deadline
            time.sleep(0.02)
        toolkit.cancel_active_and_wait()
        thread.join(timeout=2)
        assert not thread.is_alive()
        assert result[0].data["code"] == "tool_cancelled"
        assert toolkit.last_task["status"] == "cancelled"
        episode = toolkit.state.load(
            toolkit.last_task["execution_id"] + ".json", step=None
        )
        assert episode["task"]["stop"]["stop_confirmed"] is True
        assert any(
            e["kind"] == "cancelled" and e["data"]["stop"]["stop_confirmed"]
            for e in episode["events"]
        )
        toolkit.resume_calls()
        assert not toolkit.execute_tool("observe_scene", {}).is_error
    finally:
        close(toolkit, client, daemons)
        thread.join(timeout=2)


def test_unknown_component_rejected_before_connecting(tmp_path):
    with pytest.raises(ValueError, match="env component"):
        get_robot_spec("gento").init_runtime(
            None, tmp_path, NullDashboardEventSink(), {"vla"}
        )


def test_tool_pose_skill_uses_shared_runtime_and_measured_evidence(
    tmp_path, monkeypatch
):
    toolkit, client, daemons = build(tmp_path, monkeypatch)
    try:
        result = toolkit.execute_tool(
            "move_arm",
            {"side": "left", "delta_xyz_m": [0.0, 0.0, 0.0], "duration_s": 0.8},
        )
        assert not result.is_error, result.data
        assert result.data["tool_pose_goal_verified"]
        assert result.data["joint_goal_verified"]
        assert result.data["stop"]["stop_confirmed"]
        assert not result.data["object_task_success_verified"]
        finish = toolkit.execute_tool(
            "finish", {"status": "success", "summary": "Model tool hold"}
        )
        assert not finish.is_error, finish.data
        assert finish.data["tool_pose_goal_verified"]
        # The mocked hold solver cannot justify another pose. No command follows.
        rejected = toolkit.execute_tool(
            "move_arm", {"side": "left", "delta_xyz_m": [0.01, 0.0, 0.0]}
        )
        assert rejected.is_error
        assert not toolkit.joint_goal_verified()
        assert not toolkit.execute_tool(
            "finish", {"status": "failure", "summary": "Rejected"}
        ).data["tool_pose_goal_verified"]
    finally:
        close(toolkit, client, daemons)


def test_camera_image_artifacts_and_gripper_result_scope(tmp_path, monkeypatch):
    toolkit, client, daemons = build(tmp_path, monkeypatch)
    try:
        frame = toolkit.execute_tool("get_camera_frame", {"camera": "wrist_left"})
        assert not frame.is_error, frame.data
        assert len(frame.images) == 1
        assert toolkit.state.exists("wrist_left_123456789.png", step=None)
        assert toolkit.state.load("wrist_left_123456789.png", step=None).shape == (
            720,
            1280,
            3,
        )
        rgbd = toolkit.execute_tool("get_rgbd_frame", {"serial": "261922074849"})
        assert not rgbd.is_error, rgbd.data
        assert len(rgbd.images) == 1
        assert not rgbd.data["camera_to_robot_extrinsics_verified"]
        depth_path = next(tmp_path.rglob("rgbd_261922074849_*.npy"))
        import numpy as np

        assert np.load(depth_path, allow_pickle=False).shape == (720, 1280)
        result = toolkit.execute_tool(
            "set_gripper",
            {"side": "left", "target_normalized": 0.95, "duration_s": 2.0},
        )
        assert not result.is_error, result.data
        assert result.data["gripper_response_verified"]
        assert not result.data["gripper_goal_verified"]
        assert result.data["stop"]["stop_confirmed"]
        assert result.data["actuator_evidence"][0]["completion"] == "settled"
        assert not result.data["joint_goal_verified"]
        assert not result.data["object_task_success_verified"]
        assert toolkit.execute_tool(
            "finish",
            {"status": "success", "summary": "Gripper", "assessment": "joint_executor"},
        ).is_error
        assert not toolkit.execute_tool(
            "finish",
            {
                "status": "success",
                "summary": "Measured stable gripper feedback",
                "assessment": "gripper_executor",
            },
        ).is_error
        strict = toolkit.execute_tool(
            "set_gripper",
            {
                "side": "left",
                "target_normalized": 1.0,
                "duration_s": 2.0,
                "completion": "target",
            },
        )
        assert not strict.is_error, strict.data
        assert strict.data["gripper_goal_verified"]
        assert strict.data["gripper_response_verified"]
    finally:
        close(toolkit, client, daemons)
