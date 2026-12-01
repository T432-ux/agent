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

"""RPent registry and lifecycle for the Gento joint executor."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any

from rpent.dashboard.events import DashboardEventSink
from rpent.memory import MemoryManager
from rpent.robots.prompt_bundle import PromptBundle
from rpent.robots.robot_spec import RobotSpec, RunConfig

ROOT = Path(__file__).resolve().parents[1]


def _system(variables: dict[str, Any]) -> str:
    return (
        "Control Gento through registered tools. Start with observe_scene or get_arm_pose. "
        "Use get_camera_frame to inspect head_left/head_right/wrist_left/wrist_right. "
        "These are fresh timestamped images with optical distortion retained. They have "
        "factory intrinsics but no measured camera-to-robot mounting transform, so do not "
        "infer metric robot coordinates directly from pixels. "
        "get_rgbd_frame captures D435 serial 261922074849 or D455 serial 262622300609 "
        "through the official SDK while no motion task is active. Its depth in meters "
        "is aligned to that device's color view; neither RealSense has a verified "
        "robot mounting transform. Do not assign it to a head or wrist slot. "
        "get_arm_pose returns seven measured joint_positions_rad in named order and the "
        "official URDF left_tool/right_tool pose in base_link. move_arm_joints accepts "
        "seven absolute radians for one arm, with a finite duration_s. Each joint may "
        "change at most 0.05 rad per action, speed is limited to 0.04 rad/s and acceleration "
        "to 0.08 rad/s^2. Start from measured positions, use small changes and inspect each "
        "result before another action. The executor interpolates locally, verifies measured "
        "arrival and releases input to idle. Session cancellation stops the active task. "
        "gento-readonly observes; gento-control enables these bounded actions. Both arms "
        "must already be in the official joint impedance state (2); startup never enables "
        "servos or clears faults. move_arm applies a small base_link translation and "
        "extrinsic XYZ rotation to the current official left_tool/right_tool frame, "
        "using bounded joint interpolation and measured arrival. It does not require "
        "camera/TCP calibration, a full scene model, or grasp detectors. "
        "geometry_status describes the separate automatic visual grasp/place pipeline. "
        "localize_rgbd_pixel measures a visible surface point in camera coordinates only. "
        "plan_arm_pose previews nearby official tool-frame IK and sampled mesh collisions; "
        "it has no executable plan and omits finger and environment geometry. Use move_arm "
        "for current-pose offsets through the finite executor. "
        "set_gripper sends normalized motor targets in [0,1] "
        "using the official map motor_rad=1.6*(1-u). Each call changes the motor target by "
        "at most 0.15 rad and requires idle arms. Read gripper feedback before choosing "
        "small targets. Default completion='settled' verifies fresh stationary feedback, "
        "which may differ from the target. completion='target' additionally requires "
        "motor error within 0.05 rad. Read response_changed, motor_error_rad and "
        "gripper_goal_verified separately; stable feedback does not prove closure or grasp. "
        "assess_gripper_state reports motor measurements; 1.6 rad is an official command "
        "limit, not a calibrated closed-finger endpoint. On goal timeout stop the task; "
        "do not continue increasing closure or relabel it as successful contact. "
        "DM gripper status 0 means disabled and status 1 means enabled normally. "
        "Do not synthesize unsupported "
        "capabilities from joint targets. finish with assessment='joint_executor' only for "
        "verified joint/tool-frame action completion, 'gripper_executor' for measured gripper responses, "
        "or 'agent_observation' for an observation task. "
        "Joint arrival does not verify grasping, placement or other object tasks."
    )


def _user(variables: dict[str, Any]) -> str:
    return str(
        variables.get("instruction", "Read current joint feedback and report it.")
    )


def _add_cli_args(parser: argparse.ArgumentParser, use_dashboard: bool) -> None:
    parser.add_argument("--gento-project", type=Path, default=ROOT.parent)
    parser.add_argument("--gento-python", type=Path)
    parser.add_argument("--gento-no-cameras", action="store_true")
    parser.add_argument(
        "--gento-backend",
        choices=("gento-readonly", "gento-control"),
        default="gento-readonly",
    )
    parser.add_argument(
        "--gento-instruction", default="Read current joint feedback and report it."
    )


def _parse_config(args: argparse.Namespace) -> RunConfig:
    return RunConfig(
        recipe_tag="gento_joint_task",
        output_dir=Path(args.output_dir or ROOT / "runs/rpent").resolve(),
        prompt_vars={"instruction": args.gento_instruction},
        task_desc={
            "backend": args.gento_backend,
            "instruction": args.gento_instruction,
        },
    )


def _prepare_memory(args: argparse.Namespace, config: RunConfig) -> None:
    config.prompt_vars["memory_dir"] = str(config.output_dir / "rpent_memory")


def _init_runtime(
    args: argparse.Namespace,
    output_dir: Path,
    dashboard_events: DashboardEventSink,
    components: set[str] | None,
) -> tuple[list, dict[str, Any]]:
    if components is not None and components != {"env"}:
        raise ValueError("Gento provides only the env component")
    project = args.gento_project.resolve()
    if str(project / "src") not in sys.path:
        sys.path.insert(0, str(project / "src"))
    from gpt_g1.agent_client import ServiceClient

    os.environ.setdefault(
        "GENTO_BRIDGE_TOKEN_FILE", str(project / "gento02/.runtime/bridge-token")
    )
    client = ServiceClient(
        project,
        output_dir / "executor",
        backend=args.gento_backend,
        python=args.gento_python,
        cameras=not args.gento_no_cameras,
    )
    return [client], {"client": client, "output_dir": output_dir}


def get_robot_spec() -> RobotSpec:
    """Return the descriptor for observation and bounded joint control."""
    return RobotSpec(
        name="gento",
        prompts=PromptBundle(system=_system, user=_user),
        add_cli_args=_add_cli_args,
        parse_config=_parse_config,
        init_runtime=_init_runtime,
        prepare_memory=_prepare_memory,
        is_real_robot=True,
        requires_operator_terminal=False,
        supports_exploration=False,
    )


def get_toolkit(
    *,
    runtime_kwargs: dict[str, Any],
    dashboard_events: DashboardEventSink,
    config: RunConfig,
):
    """Build Gento tools with the shared runtime, state and local memory owners."""
    from .toolkit import GentoToolkit

    return GentoToolkit(
        client=runtime_kwargs["client"],
        output_dir=config.output_dir,
        dashboard_events=dashboard_events,
        memory=MemoryManager(
            root=config.prompt_vars.get(
                "memory_dir", config.output_dir / "rpent_memory"
            )
        ),
    )
