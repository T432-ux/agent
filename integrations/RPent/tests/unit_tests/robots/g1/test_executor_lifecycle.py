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

"""Real RPent registry/toolkit to a real local mock-executor subprocess."""

import os
import subprocess
from argparse import ArgumentParser
from pathlib import Path

from rpent.dashboard.events import NullDashboardEventSink
from rpent.robots.base import enumerate_robots, get_robot_spec, get_toolkit


def test_registry_task_execution_memory_and_owned_cleanup(tmp_path):
    assert "g1" in enumerate_robots()
    spec = get_robot_spec("g1")
    parser = ArgumentParser()
    parser.add_argument("--output-dir", default=str(tmp_path))
    spec.add_cli_args(parser, False)
    args = parser.parse_args([])
    config = spec.parse_config(args)
    spec.prepare_memory(args, config)
    daemons, kwargs = spec.init_runtime(args, tmp_path, NullDashboardEventSink(), None)
    client = kwargs["client"]
    toolkit = None
    try:
        toolkit = get_toolkit(
            "g1",
            runtime_kwargs=kwargs,
            dashboard_events=NullDashboardEventSink(),
            config=config,
        )
        assert toolkit.execute_tool(
            "finish", {"status": "success", "summary": "invented"}
        ).is_error
        observed = toolkit.execute_tool("observe_scene", {})
        assert not observed.is_error
        assert observed.data["validation_scope"] == "simulation_only"
        result = toolkit.execute_tool(
            "run_pick_place", {"object_id": "bread", "target_id": "green_box"}
        )
        assert not result.is_error, result.data
        assert result.data["task"]["status"] == "completed"
        assert result.data["task"]["command_count"] == 9
        assert toolkit.solved()
        memory = toolkit.execute_tool(
            "search_experience", {"skill_id": "pick_and_place.left.v1"}
        )
        assert len(memory.data["candidates"]) == 1
        assert not memory.data["candidates"][0]["hardware_execution_ready"]
        assert toolkit.execute_tool(
            "finish", {"status": "success", "summary": "Recorded mock success"}
        ).data["_finish"]
        assert (tmp_path / "states.json").is_file()
    finally:
        if toolkit:
            toolkit.close()
        for daemon in daemons:
            daemon.stop()
    assert client.process.poll() == 0
    assert not client._reader.is_alive()


def test_spec_rejects_unknown_components_without_connecting(tmp_path):
    spec = get_robot_spec("g1")
    import pytest

    with pytest.raises(ValueError):
        spec.init_runtime(None, tmp_path, NullDashboardEventSink(), {"vla"})


def _native_toolkit(tmp_path, monkeypatch, mode):
    """Run the actual native CLI branch with simulated IO in its child process."""
    project = Path(__file__).resolve().parents[6]
    popen = subprocess.Popen

    def launch(command, **kwargs):
        command = list(command)
        index = command.index("-m")
        assert command[index + 1] == "gpt_g1"
        command[index : index + 2] = [
            "-c",
            "from test_g1_direct_control import serve_fake_native; serve_fake_native()",
        ]
        kwargs["env"]["PYTHONPATH"] += os.pathsep + str(project / "tests")
        return popen(command, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", launch)
    spec = get_robot_spec("g1")
    parser = ArgumentParser()
    parser.add_argument("--output-dir", default=str(tmp_path))
    spec.add_cli_args(parser, False)
    args = parser.parse_args(["--g1-backend", mode, "--g1-no-cameras"])
    config = spec.parse_config(args)
    daemons, kwargs = spec.init_runtime(args, tmp_path, NullDashboardEventSink(), None)
    toolkit = get_toolkit(
        "g1",
        runtime_kwargs=kwargs,
        dashboard_events=NullDashboardEventSink(),
        config=config,
    )
    return toolkit, kwargs["client"], daemons


def test_direct_native_tools_without_geometry_through_subprocess(tmp_path, monkeypatch):
    toolkit, client, daemons = _native_toolkit(tmp_path, monkeypatch, "g1-control")
    try:
        assert client.ready["can_command"] is True
        assert client.ready["validation_scope"] == "hardware_control"
        assert toolkit.execute_tool(
            "finish",
            {
                "status": "success",
                "summary": "No action",
                "assessment": "agent_observation",
            },
        ).is_error
        pose = toolkit.execute_tool("get_arm_pose", {"side": "left"})
        assert not pose.is_error, pose.data
        assert pose.data["controlled_link"] == "arm_left_link7"
        inspected = toolkit.execute_tool(
            "finish",
            {
                "status": "success",
                "summary": "Read the current wrist pose without motion",
                "assessment": "agent_observation",
            },
        )
        assert not inspected.is_error
        assert inspected.data["object_task_success_verified"] is False
        assert toolkit.last_task is None
        target = pose.data["joint_positions_rad"]
        target[0] += 0.005
        for name, arguments in (
            ("move_arm_joints", {"side": "left", "joint_positions_rad": target}),
            ("move_arm", {"side": "left", "delta_xyz_m": [0, 0, 0.005]}),
            ("set_gripper", {"side": "right", "target_normalized": 0.5}),
            ("stop_motion", {"side": "left"}),
            ("resume_motion", {"side": "left"}),
        ):
            result = toolkit.execute_tool(name, arguments)
            assert not result.is_error, result.data
            assert result.data["task"]["status"] == "completed"
            assert result.data["task"]["object_task_success"] is None
            assert result.data["feedback_events"]
        assert not toolkit.solved()
        assessed = toolkit.execute_tool(
            "finish",
            {
                "status": "success",
                "summary": "Observed completion of direct actions",
                "assessment": "agent_observation",
            },
        )
        assert not assessed.is_error
        assert assessed.data["_finish"] is True
        assert assessed.data["object_task_success_verified"] is False
        assert not toolkit.solved()
        assert toolkit.execute_tool(
            "finish",
            {
                "status": "success",
                "summary": "Independent success",
                "assessment": "executor",
            },
        ).is_error
        memory = toolkit.execute_tool(
            "search_experience", {"skill_id": "g1.sequence.left.v1"}
        )
        assert not memory.is_error, memory.data
        assert memory.data["candidates"]
        assert all(
            c["validation_scope"] == "hardware_control"
            for c in memory.data["candidates"]
        )
        assert (tmp_path / "states.json").exists()
    finally:
        toolkit.close()
        for daemon in daemons:
            daemon.stop()
    assert client.process.poll() == 0
    assert not client._reader.is_alive()


def test_native_readonly_rejects_direct_actions_and_invalid_arguments(
    tmp_path, monkeypatch
):
    toolkit, client, daemons = _native_toolkit(tmp_path, monkeypatch, "g1-readonly")
    try:
        assert client.ready["can_command"] is False
        for name, arguments in (
            ("move_arm_joints", {"side": "left", "joint_positions_rad": [0] * 7}),
            ("move_arm", {"side": "left", "delta_xyz_m": [0, 0, 0.005]}),
            ("set_gripper", {"side": "left", "target_normalized": 0.5}),
            ("resume_motion", {"side": "left"}),
            ("stop_motion", {"side": "right"}),
        ):
            assert toolkit.execute_tool(name, arguments).is_error
        assert toolkit.execute_tool(
            "set_gripper", {"side": "invalid", "target_normalized": 0.5}
        ).is_error
        status = toolkit.execute_tool("geometry_status", {})
        assert not status.is_error
        assert status.data["transport"]["can_command"] is False
        toolkit.execute_tool("observe_scene", {})
        inspected = toolkit.execute_tool(
            "finish",
            {
                "status": "success",
                "summary": "Read the current robot state",
                "assessment": "agent_observation",
            },
        )
        assert not inspected.is_error
        assert inspected.data["observation_reference"]["observation_id"]
    finally:
        toolkit.close()
        for daemon in daemons:
            daemon.stop()


def test_prompt_exposes_direct_control_and_separate_result_assessment():
    system = get_robot_spec("g1").prompts.render("system", variables={})
    for name in (
        "move_arm_joints",
        "get_arm_pose",
        "move_arm",
        "set_gripper",
        "resume_motion",
        "stop_motion",
        "agent_observation",
        "g1-control",
    ):
        assert name in system
