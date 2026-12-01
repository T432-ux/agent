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

"""Gento camera observations and finite actuator tasks with measured results."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any, Literal

from rpent.dashboard.events import DashboardEventSink
from rpent.memory import MemoryManager
from rpent.session.base import EnvState
from rpent.tools.base import ToolResult, iter_tools, tool
from rpent.tools.toolkit import Toolkit


class GentoToolkit(Toolkit):
    """Expose Gento observations and bounded actions through RPent's lifecycle."""

    def __init__(
        self,
        *,
        client: Any,
        output_dir: Path,
        dashboard_events: DashboardEventSink,
        memory: MemoryManager,
    ) -> None:
        super().__init__(
            dashboard_events=dashboard_events, state=EnvState(output_dir), memory=memory
        )
        self.client = client
        self.last_task: dict[str, Any] | None = None
        self.last_goal_kind: str | None = None
        self.last_verification: dict[str, Any] = {}
        self.last_bridge_result: dict[str, Any] | None = None
        self.observation_reference: dict[str, Any] | None = None
        for declaration in iter_tools(self):
            self.add_tool(declaration, replace=declaration.name == "finish")

    @tool(readonly=True)
    def observe_scene(self) -> ToolResult:
        """Read Gento joint/controller feedback; this view contains no camera image."""
        observation = self.client.call("observe_scene")
        self.observation_reference = {"observation_id": observation["observation_id"]}
        return ToolResult(data=observation)

    @tool(readonly=True)
    def get_arm_pose(self, side: Literal["left", "right"]) -> ToolResult:
        """Read seven measured radians and the official tool-link pose in base_link."""
        pose = self.client.call("get_arm_pose", {"side": side})
        self.observation_reference = {"observation_id": pose["observation_id"]}
        return ToolResult(data=pose)

    @tool(readonly=True)
    def get_camera_frame(
        self, camera: Literal["head_left", "head_right", "wrist_left", "wrist_right"]
    ) -> ToolResult:
        """Read one fresh camera image with its exact source timestamp.

        Args:
            camera: One head eye or wrist camera; images retain optical distortion.
        """
        metadata = self.client.call("get_camera_frame", {"camera": camera})
        image = Path(metadata["view_artifact"]).read_bytes()
        import imageio.v3 as iio

        artifact_name = f"{camera}_{metadata['source_timestamp_ns']}.png"
        if (
            self.state.save(
                artifact_name, iio.imread(image, extension=".jpg"), step=None
            )
            is None
        ):
            raise OSError("Could not save the camera observation in RPent artifacts")
        if self.state.save(artifact_name + ".json", metadata, step=None) is None:
            raise OSError("Could not save the camera source metadata")
        self.observation_reference = {
            "camera": camera,
            "source_timestamp_ns": metadata["source_timestamp_ns"],
            "artifact": metadata["artifact"],
        }
        return ToolResult(data=metadata, images=[image])

    @tool(readonly=True)
    def get_rgbd_frame(
        self, serial: Literal["261922074849", "262622300609"]
    ) -> ToolResult:
        """Capture RGB-D through the installed official SDK while no task is moving.

        Args:
            serial: D435 (261922074849) or D455 (262622300609); mounting is unassigned.

        Depth is aligned to this device's color image and stored in meters, with
        invalid pixels as NaN. Robot coordinates and metric accuracy are unverified.
        """
        metadata = self.client.call("get_rgbd_frame", {"camera": serial}, timeout_s=75)
        import imageio.v3 as iio
        import numpy as np

        artifact = f"rgbd_{serial}_{uuid.uuid4().hex}"
        color = Path(metadata["color_artifact"]).read_bytes()
        depth = np.load(metadata["depth_artifact"], allow_pickle=False)
        for suffix, value in (
            (".png", iio.imread(color, extension=".jpg")),
            (".npy", depth),
            (".json", metadata),
        ):
            if self.state.save(artifact + suffix, value, step=None) is None:
                raise OSError("Could not save the RGB-D observation in RPent artifacts")
        self.observation_reference = {
            "serial": serial,
            "artifact": metadata["metadata_artifact"],
        }
        return ToolResult(data=metadata, images=[color])

    @tool
    def move_arm_joints(
        self,
        side: Literal["left", "right"],
        joint_positions_rad: list[float],
        duration_s: float = 3.0,
    ) -> ToolResult:
        """Move one arm a bounded distance and wait for measured arrival and idle.

        Args:
            side: Arm to move; other joints hold their captured positions.
            joint_positions_rad: Seven absolute radians, at most 0.05 rad from current.
            duration_s: Interpolation time, 0.5 to 15 seconds; speed limits still apply.
        """
        return self._run_sequence(
            "joint",
            side,
            {
                "side": side,
                "positions_rad": joint_positions_rad,
                "duration_s": duration_s,
            },
        )

    @tool(readonly=True)
    def geometry_status(self) -> ToolResult:
        """Read available official geometry and missing manipulation measurements."""
        return ToolResult(data=self.client.call("geometry_status"))

    @tool
    def move_arm(
        self,
        side: Literal["left", "right"],
        delta_xyz_m: list[float],
        delta_rpy_rad: list[float] | None = None,
        duration_s: float = 3.0,
    ) -> ToolResult:
        """Offset the official tool frame in base_link and verify measured arrival.

        Translation is in meters; extrinsic XYZ rotation is in radians. The
        tool frame is left_tool/right_tool, not a calibrated fingertip. Motion
        interpolates joints, each changing at most 0.05 rad; camera calibration
        is not required. Inspect the result before another action.
        """
        step: dict[str, Any] = {
            "side": side,
            "delta_xyz_m": delta_xyz_m,
            "duration_s": duration_s,
        }
        if delta_rpy_rad is not None:
            step["delta_rpy_rad"] = delta_rpy_rad
        return self._run_sequence("cartesian", side, step)

    @tool(readonly=True)
    def localize_rgbd_pixel(self, capture_id: str, pixel_uv: list[int]) -> ToolResult:
        """Measure [u,v] from the latest RGB-D image in its camera optical frame.

        Use a surface interior with valid depth. This is a surface point, not an
        object center or a robot motion target. Capture again if the image expires.
        """
        result = self.client.call(
            "localize_rgbd_pixel", {"capture_id": capture_id, "pixel_uv": pixel_uv}
        )
        self.state.save(
            "surface_point_" + uuid.uuid4().hex + ".json", result, step=None
        )
        return ToolResult(data=result)

    @tool(readonly=True)
    def plan_arm_pose(
        self,
        side: Literal["left", "right"],
        position_m: list[float],
        quaternion_xyzw: list[float],
    ) -> ToolResult:
        """Preview nearby tool-frame IK and sampled model collisions without motion.

        The pose is in base_link, within 3 cm and 0.15 rad of the current tool.
        The result has no executable plan ID and omits fingers and environment.
        """
        result = self.client.call(
            "plan_arm_pose",
            {
                "side": side,
                "position_m": position_m,
                "quaternion_xyzw": quaternion_xyzw,
            },
            timeout_s=25,
        )
        self.state.save("pose_preview_" + uuid.uuid4().hex + ".json", result, step=None)
        return ToolResult(data=result)

    @tool(readonly=True)
    def assess_gripper_state(
        self,
        side: Literal["left", "right"],
        target_normalized: float | None = None,
    ) -> ToolResult:
        """Read motor error and speed; finger width, contact and grasp remain unknown."""
        arguments: dict[str, Any] = {"side": side}
        if target_normalized is not None:
            arguments["target_normalized"] = target_normalized
        result = self.client.call("assess_gripper_state", arguments)
        self.observation_reference = {"observation_id": result["observation_id"]}
        self.state.save(
            "gripper_measurement_" + uuid.uuid4().hex + ".json", result, step=None
        )
        return ToolResult(data=result)

    @tool
    def set_gripper(
        self,
        side: Literal["left", "right"],
        target_normalized: float,
        duration_s: float = 3.0,
        completion: Literal["settled", "target"] = "settled",
    ) -> ToolResult:
        """Move one gripper a bounded amount and return fresh stable feedback.

        Args:
            side: Selected gripper; arms remain idle.
            target_normalized: Official command in [0, 1]; motor target is 1.6*(1-u).
            duration_s: Interpolation duration in seconds, 0.5 to 15.
            completion: settled verifies a stable response; target also requires motor arrival.

        Each action changes the motor target by at most 0.15 rad. Motor arrival
        uses this adapter's 0.05 rad tolerance, not a manufacturer accuracy claim.
        It does not verify width, contact or grasp. Other publishers interrupt it.
        """
        return self._run_sequence(
            "gripper",
            side,
            {
                "side": side,
                "target_normalized": target_normalized,
                "duration_s": duration_s,
                "completion": completion,
            },
        )

    def _run_sequence(self, kind: str, side: str, step: dict[str, Any]) -> ToolResult:
        self.last_task = None
        self.last_goal_kind = kind
        self.last_verification = {}
        self.last_bridge_result = None
        if not self.client.ready.get("can_command", False):
            return ToolResult(data={"error": "Select gento-control to enable actions"})
        observation = self.client.call("observe_scene")
        plan = self.client.call(
            "prepare_skill",
            {
                "skill_id": f"gento.{kind}_sequence.v1",
                "observation_id": observation["observation_id"],
                "steps": [step],
                "constraints": {
                    "allowed_parts": [
                        side + ("_gripper" if kind == "gripper" else "_arm")
                    ]
                },
            },
            timeout_s=25,
        )
        task = self.client.call(
            "start_skill",
            {"plan_id": plan["plan_id"], "request_id": "rpent_" + uuid.uuid4().hex},
        )
        execution_id = task["execution_id"]
        try:
            self.last_task = self.client.wait_task(
                execution_id, cancel_check=self.raise_if_cancelled
            )
        except BaseException:
            # wait_task already requests cancellation. Drain the terminal result so
            # RPent's cancel-and-wait boundary includes the measured stop evidence.
            self.last_task = self.client.wait_task(execution_id, timeout_s=8)
            self._save_episode(execution_id)
            raise
        self._save_episode(execution_id)
        result = {
            "task": self.last_task,
            "joint_goal_verified": self.joint_goal_verified(),
            "gripper_goal_verified": self.gripper_goal_verified(),
            "gripper_response_verified": self.gripper_response_verified(),
            "tool_pose_goal_verified": self.last_verification.get(
                "tool_pose_goal_verified", False
            ),
            "stop": (self.last_bridge_result or {}).get(
                "stop", self.last_task.get("stop")
            ),
            "actuator_evidence": (self.last_bridge_result or {}).get(
                "goal_evidence", []
            ),
            "object_task_success_verified": False,
        }
        if self.last_task["status"] != "completed":
            result["error"] = self.last_task.get("error") or self.last_task["status"]
        return ToolResult(data=result)

    def _save_episode(self, execution_id: str) -> None:
        episode = self.client.call("export_episode", {"execution_id": execution_id})
        self.state.save(execution_id + ".json", episode, step=None)
        for event in episode["events"]:
            if event["kind"] == "task_verified":
                self.last_verification = event["data"]
            elif event["kind"] == "stage_completed":
                self.last_bridge_result = event["data"].get("evidence")

    def joint_goal_verified(self) -> bool:
        """Whether the last joint task has measured executor completion."""
        return bool(
            self.last_task
            and self.last_goal_kind in ("joint", "cartesian")
            and self.last_task["status"] == "completed"
            and self.last_task.get("task_verified") is True
            and self.last_verification.get("joint_goal_verified") is True
        )

    def gripper_goal_verified(self) -> bool:
        """Whether the last gripper task reached a measured motor target."""
        return bool(
            self.last_task
            and self.last_goal_kind == "gripper"
            and self.last_task["status"] == "completed"
            and self.last_task.get("task_verified") is True
            and self.last_verification.get("gripper_goal_verified") is True
        )

    def gripper_response_verified(self) -> bool:
        """Whether the last gripper action produced fresh stable feedback."""
        return bool(
            self.last_task
            and self.last_goal_kind == "gripper"
            and self.last_task["status"] == "completed"
            and self.last_task.get("task_verified") is True
            and self.last_verification.get("gripper_response_verified") is True
        )

    @tool(readonly=True)
    def finish(
        self,
        status: Literal["success", "failure"],
        summary: str,
        assessment: Literal[
            "joint_executor", "gripper_executor", "agent_observation"
        ] = "joint_executor",
    ) -> ToolResult:
        """Finish an actuator or observation task with an explicitly scoped assessment."""
        verified = self.joint_goal_verified()
        if status == "success" and not (
            (assessment == "joint_executor" and verified)
            or (assessment == "gripper_executor" and self.gripper_response_verified())
            or (assessment == "agent_observation" and self.observation_reference)
        ):
            return ToolResult(
                data={"error": "No evidence for the requested assessment"}
            )
        result = {
            "_finish": True,
            "status": status,
            "summary": summary,
            "assessment": assessment,
            "joint_goal_verified": verified,
            "gripper_goal_verified": self.gripper_goal_verified(),
            "gripper_response_verified": self.gripper_response_verified(),
            "tool_pose_goal_verified": self.last_verification.get(
                "tool_pose_goal_verified", False
            ),
            "object_task_success_verified": False,
            "observation_reference": self.observation_reference,
        }
        self.state.save("task_assessment.json", result, step=None)
        return ToolResult(data=result)

    def get_env_state(
        self, *, command: dict[str, Any], result: dict[str, Any], elapsed_s: float
    ) -> ToolResult:
        """Record actual feedback after each advancing action."""
        observation = self.client.call("observe_scene")
        self.observation_reference = {"observation_id": observation["observation_id"]}
        with self.state.record_step(
            state=observation,
            terminated=False,
            command=command,
            result=result,
            elapsed_s=elapsed_s,
        ):
            self.state.save("observation.json", observation)
        return ToolResult(data=dict(observation, **result))

    def solved(self) -> bool:
        """Gento has no independent object-task success detector."""
        return False

    def close(self) -> None:
        """Drain cancellation and close the owned agent subprocess."""
        try:
            super().close()
        finally:
            self.client.close()
