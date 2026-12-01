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

"""Registry and lifecycle wiring for the isolated G1 executor process."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from rpent.dashboard.events import DashboardEventSink
from rpent.memory import MemoryManager
from rpent.robots.prompt_bundle import PromptBundle
from rpent.robots.robot_spec import RobotSpec, RunConfig


def _system(variables: dict[str, Any]) -> str:
    return (
        "Control G1 with registered tools. Read observe_scene and inspect get_camera_frame "
        "when useful, then choose the next finite action from current feedback. "
        "move_arm_joints accepts seven absolute joint angles in radians. get_arm_pose reads "
        "the URDF wrist link7 in base_link; move_arm applies a translation in meters and "
        "rotation in radians in base_link to that link, using a joint-interpolated path. "
        "set_gripper accepts a normalized target and returns measured settled feedback. "
        "These direct actions do not require camera/TCP calibration, a scene bundle, or "
        "grasp/support detectors. Inspect the result before deciding the next action; "
        "the service generates trajectories and handles feedback locally. "
        "The observation's can_command reports actuation availability; the separate "
        "hardware_execution_ready field is a physical-validation label. "
        "g1-control enables real actions; g1-readonly remains observation-only. "
        "resume_motion explicitly requests SERVO from a healthy stationary STOP; "
        "stop_motion requests and verifies STOP. Neither resets the robot. "
        "Use run_pick_place only for the mock fixture or a configured automatic grasp/place "
        "pipeline; geometry_status describes that pipeline's prerequisites. "
        "A settled gripper does not prove grasp. For observation tasks or after direct actions, "
        "finish with assessment='agent_observation' and describe the observed result. "
        "Use assessment='executor' for independently verified skill outcomes."
    )


def _user(variables: dict[str, Any]) -> str:
    return str(
        variables.get(
            "instruction",
            "Observe the current scene and report available capabilities.",
        )
    )


def _add_cli_args(parser: argparse.ArgumentParser, use_dashboard: bool) -> None:
    parser.add_argument(
        "--g1-project", type=Path, default=Path(__file__).resolve().parents[4]
    )
    parser.add_argument("--g1-python", type=Path)
    parser.add_argument(
        "--g1-backend",
        choices=("mock", "g1-readonly", "g1-control"),
        default="mock",
        help="g1-control enables native actions; connecting does not move or reset G1",
    )
    parser.add_argument("--g1-geometry", type=Path)
    parser.add_argument("--g1-perception", type=Path)
    parser.add_argument("--g1-no-cameras", action="store_true")
    parser.add_argument(
        "--g1-instruction",
        default="Place bread in green_box using the left arm and withdraw.",
    )


def _parse_config(args: argparse.Namespace) -> RunConfig:
    output = Path(args.output_dir or "logs/g1").resolve()
    return RunConfig(
        recipe_tag="g1_task",
        output_dir=output,
        prompt_vars={"instruction": args.g1_instruction},
        task_desc={"backend": args.g1_backend, "instruction": args.g1_instruction},
    )


def _prepare_memory(args: argparse.Namespace, config: RunConfig) -> None:
    # G1 candidates remain local; never synchronize unvalidated physical recipes.
    config.prompt_vars["memory_dir"] = str(config.output_dir / "rpent_memory")


def _init_runtime(
    args: argparse.Namespace,
    output_dir: Path,
    dashboard_events: DashboardEventSink,
    components: set[str] | None,
) -> tuple[list, dict[str, Any]]:
    if components is not None and components != {"env"}:
        raise ValueError("G1 provides only the env component")
    project = args.g1_project.resolve()
    # Import only the SDK-free bridge in this interpreter. Native dependencies
    # stay in the owned robot Python subprocess.
    if str(project / "src") not in sys.path:
        sys.path.insert(0, str(project / "src"))
    from gpt_g1.agent_client import ServiceClient

    client = ServiceClient(
        project,
        output_dir / "executor",
        backend=args.g1_backend,
        python=args.g1_python,
        cameras=not args.g1_no_cameras,
        geometry=args.g1_geometry,
        perception=args.g1_perception,
    )
    return [client], {"client": client, "output_dir": output_dir}


def get_robot_spec() -> RobotSpec:
    """Return G1's existing-registry descriptor; startup never resets hardware."""
    return RobotSpec(
        name="g1",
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
    """Build the typed toolkit with RPent's state and local memory owners."""
    from robots.g1.toolkit import G1Toolkit

    return G1Toolkit(
        client=runtime_kwargs["client"],
        output_dir=config.output_dir,
        dashboard_events=dashboard_events,
        memory=MemoryManager(
            root=config.prompt_vars.get(
                "memory_dir", config.output_dir / "rpent_memory"
            )
        ),
    )
