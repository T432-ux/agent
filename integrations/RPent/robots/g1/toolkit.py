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

"""Typed task tools: RPent plans tasks; the G1 service owns all action phases."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any, Literal

from rpent.dashboard.events import DashboardEventSink
from rpent.memory import MemoryManager
from rpent.session.base import EnvState
from rpent.tools.base import ToolResult, iter_tools, tool
from rpent.tools.toolkit import Toolkit


class G1Toolkit(Toolkit):
    def __init__(
        self,
        *,
        client: Any,
        output_dir: Path,
        dashboard_events: DashboardEventSink,
        memory: MemoryManager,
    ):
        super().__init__(
            dashboard_events=dashboard_events, state=EnvState(output_dir), memory=memory
        )
        self.client = client
        self.last_task: dict[str, Any] | None = None
        self.observation_reference: dict[str, Any] | None = None
        for declaration in iter_tools(self):
            self.add_tool(declaration, replace=declaration.name == "finish")

    @tool(readonly=True)
    def observe_scene(self) -> ToolResult:
        """Read current cached state; images are requested separately when useful."""
        observation = self.client.call("observe_scene")
        self.observation_reference = {"observation_id": observation["observation_id"]}
        return ToolResult(data=observation)

    @tool(readonly=True)
    def get_camera_frame(self, camera: str) -> ToolResult:
        """Fetch one current camera view when visual inspection is needed."""
        if self.client.ready["validation_scope"] == "simulation_only":
            return ToolResult(data={"error": "The mock fixture has no camera images"})
        metadata = self.client.call("get_camera_frame", {"camera": camera})
        self.observation_reference = {
            "camera": camera,
            "artifact": metadata.get("artifact"),
        }
        path = metadata.get("view_artifact")
        return ToolResult(
            data=metadata, images=[Path(path).read_bytes()] if path else []
        )

    @tool(readonly=True)
    def geometry_status(self) -> ToolResult:
        """Report calibrated geometry and detector prerequisites for native G1."""
        if self.client.ready["validation_scope"] == "simulation_only":
            return ToolResult(
                data={
                    "validation_scope": "simulation_only",
                    "geometry": "synthetic_fixture",
                }
            )
        return ToolResult(data=self.client.call("geometry_status"))

    @tool(readonly=True)
    def get_arm_pose(self, side: Literal["left", "right"]) -> ToolResult:
        """Read the URDF wrist link7 pose in base_link and seven joint angles."""
        if self.client.ready["validation_scope"] == "simulation_only":
            return ToolResult(
                data={"error": "The mock pick/place fixture has no native arm poses"}
            )
        pose = self.client.call("get_arm_pose", {"side": side})
        self.observation_reference = {
            "tool": "get_arm_pose",
            "side": side,
            "pose": pose,
        }
        return ToolResult(data=pose)

    @tool
    def move_arm_joints(
        self,
        side: Literal["left", "right"],
        joint_positions_rad: list[float],
    ) -> ToolResult:
        """Move one arm to seven absolute joint angles; wait for measured arrival.

        Args:
            side: Arm to move.
            joint_positions_rad: Seven absolute angles in radians, from current state.
        """
        return self._run_sequence(
            side, {"kind": "joint_path", "waypoints_rad": [joint_positions_rad]}
        )

    @tool
    def move_arm(
        self,
        side: Literal["left", "right"],
        delta_xyz_m: list[float],
        delta_rpy_rad: list[float] | None = None,
    ) -> ToolResult:
        """Offset the URDF wrist link7 in base_link; wait for joint feedback.

        Args:
            side: Arm to move.
            delta_xyz_m: Translation [x, y, z] in meters in base_link.
            delta_rpy_rad: Optional extrinsic XYZ rotation in base_link, radians.

        The path interpolates joints to the endpoint. The controlled point is
        link7, not an inferred finger TCP. Camera calibration is not required.
        """
        step = {"kind": "cartesian_delta", "delta_xyz_m": delta_xyz_m}
        if delta_rpy_rad is not None:
            step["delta_rpy_rad"] = delta_rpy_rad
        return self._run_sequence(side, step)

    @tool
    def set_gripper(
        self,
        side: Literal["left", "right"],
        target_normalized: float,
        expected_raw: list[float] | None = None,
    ) -> ToolResult:
        """Set one gripper and return its settled measured position.

        Args:
            side: Gripper to control.
            target_normalized: SDK target in [0, 1].
            expected_raw: Optional measured [low, high] position interval.

        Without an interval, completion means feedback settled, not verified
        target opening or object grasp. No millimeter mapping is assumed.
        """
        step = {"kind": "gripper", "target_normalized": target_normalized}
        if expected_raw is not None:
            step["expected_raw"] = expected_raw
        return self._run_sequence(side, step)

    @tool
    def resume_motion(self, side: Literal["left", "right"]) -> ToolResult:
        """Request SERVO from stationary STOP after checking the selected arm.

        This changes the shared motion-controller mode without issuing arm
        targets or resetting the robot. Startup never calls it automatically.
        """
        return self._run_sequence(side, {"kind": "resume_motion"})

    @tool
    def stop_motion(self, side: Literal["left", "right"]) -> ToolResult:
        """Request shared-controller STOP and verify selected-arm stationary feedback.

        During a running tool, use session cancellation to interrupt that action.
        This tool runs at the next available tool boundary.
        """
        return self._run_sequence(side, {"kind": "stop_motion"})

    def _can_command(self) -> bool:
        return bool(
            self.client.ready.get(
                "can_command",
                self.client.ready["validation_scope"] == "simulation_only",
            )
        )

    def _run_sequence(self, side: str, step: dict[str, Any]) -> ToolResult:
        self.last_task = None
        if not self._can_command():
            return ToolResult(
                data={
                    "error": "This session cannot command G1; select g1-control for native actions"
                }
            )
        if self.client.ready["validation_scope"] == "simulation_only":
            return ToolResult(
                data={
                    "error": "The mock fixture supports run_pick_place; direct actions use the native G1 backend"
                }
            )
        observation = self.client.call("observe_scene")
        part = "gripper" if step["kind"] == "gripper" else "arm"
        plan = self.client.call(
            "prepare_skill",
            {
                "skill_id": f"g1.sequence.{side}.v1",
                "observation_id": observation["observation_id"],
                "steps": [step],
                "constraints": {"allowed_parts": [f"{side}_{part}"]},
            },
            timeout_s=120,
        )
        return self._execute_plan(plan)

    @tool(readonly=True)
    def prepare_pick_place(
        self, object_id: str, target_id: str, side: str = "left"
    ) -> ToolResult:
        """Preview a scene-bound complete skill without starting any actions."""
        observation = self.client.call("observe_scene")
        if observation["validation_scope"] == "simulation_only":
            if side != "left":
                return ToolResult(
                    data={"error": "Mock fixture supports only the left arm"}
                )
            plan = self.client.call(
                "prepare_skill",
                {
                    "skill_id": "pick_and_place.left.v1",
                    "object_id": object_id,
                    "target_id": target_id,
                    "observation_id": observation["observation_id"],
                    "constraints": {
                        "allowed_parts": ["left_arm", "left_gripper"],
                        "return_to_start": True,
                    },
                },
            )
        else:
            plan = self.client.call(
                "prepare_manipulation",
                {
                    "object_id": object_id,
                    "target_id": target_id,
                    "side": side,
                    "observation_id": observation["observation_id"],
                },
                timeout_s=120,
            )
        return ToolResult(data=plan)

    @tool
    def run_pick_place(
        self, object_id: str, target_id: str, side: str = "left"
    ) -> ToolResult:
        """Run one complete skill and wait for its terminal event without per-stage model calls."""
        self.last_task = None
        if not self._can_command():
            return ToolResult(
                data={"error": "This native G1 session is observation-only"}
            )
        prepared = self.prepare_pick_place(
            object_id=object_id, target_id=target_id, side=side
        )
        if prepared.is_error:
            return prepared
        return self._execute_plan(prepared.data)

    def _execute_plan(self, plan: dict[str, Any]) -> ToolResult:
        task = self.client.call(
            "start_skill",
            {
                "plan_id": plan["plan_id"],
                "request_id": "rpent_" + uuid.uuid4().hex,
            },
        )
        self.last_task = self.client.wait_task(
            task["execution_id"], cancel_check=self.raise_if_cancelled
        )
        episode = self.client.call(
            "export_episode", {"execution_id": task["execution_id"]}
        )
        self.state.save(task["execution_id"] + ".json", episode, step=None)
        from gpt_g1.agent_memory import MemoryStore, evaluate_episodes

        candidate = MemoryStore(self.client.data_dir / "memory").ingest(episode)
        self.state.save(
            task["execution_id"] + "_evaluation.json",
            evaluate_episodes([episode]),
            step=None,
        )
        result = {
            "task": self.last_task,
            "command_count": self.last_task["command_count"],
            "memory_candidate": candidate["memory_id"],
            "feedback_events": [
                event["data"]
                for event in episode["events"]
                if event["kind"]
                in {
                    "target_reached",
                    "gripper_target_reached",
                    "gripper_feedback_settled",
                    "motion_mode_confirmed",
                    "motion_stop_result",
                }
            ],
        }
        if self.last_task["status"] != "completed":
            result["error"] = self.last_task.get("error") or {
                "code": self.last_task["status"]
            }
        return ToolResult(data=result)

    @tool(readonly=True)
    def search_experience(self, skill_id: str) -> ToolResult:
        """Retrieve candidates matching this session's exact model, calibration and validation scope."""
        observation = self.client.call("observe_scene")
        return ToolResult(
            data={
                "candidates": self.client.call(
                    "search_memory",
                    {
                        "skill_id": skill_id,
                        "identity": observation["identity"],
                        "validation_scope": observation["validation_scope"],
                    },
                )
            }
        )

    @tool(readonly=True)
    def finish(
        self,
        status: str,
        summary: str,
        assessment: Literal["executor", "agent_observation"] = "executor",
    ) -> ToolResult:
        """Finish with an executor verdict or an explicitly attributed agent assessment.

        Agent observations after direct actions do not become detector evidence
        or independently verified object-task successes in stored episodes.
        """
        observed_native = bool(
            self.observation_reference
            and self.client.ready["validation_scope"] != "simulation_only"
        )
        if status == "success" and not (
            self.solved() or (assessment == "agent_observation" and observed_native)
        ):
            return ToolResult(data={"error": "No independently verified task success"})
        result = {
            "_finish": True,
            "status": status,
            "summary": summary,
            "assessment": assessment,
            "observation_reference": self.observation_reference,
            "object_task_success_verified": self.solved(),
        }
        self.state.save("task_assessment.json", result, step=None)
        return ToolResult(data=result)

    def get_env_state(
        self, *, command: dict[str, Any], result: dict[str, Any], elapsed_s: float
    ) -> ToolResult:
        observation = self.client.call("observe_scene")
        self.observation_reference = {"observation_id": observation["observation_id"]}
        with self.state.record_step(
            state=observation,
            terminated=self.solved(),
            command=command,
            result=result,
            elapsed_s=elapsed_s,
        ):
            self.state.save("observation.json", observation)
        return ToolResult(data=dict(observation, **result))

    def solved(self) -> bool:
        return bool(
            self.last_task
            and self.last_task["status"] == "completed"
            and self.last_task.get("task_verified") is True
            and self.last_task.get("object_task_success") is True
        )

    def close(self) -> None:
        super().close()
        self.client.close()
