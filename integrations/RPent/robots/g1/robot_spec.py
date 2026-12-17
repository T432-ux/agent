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
import hashlib
import sys
import uuid
from pathlib import Path
from typing import Any

from rpent.dashboard.events import DashboardEventSink
from rpent.memory import MemoryManager
from rpent.robots.prompt_bundle import PromptBundle
from rpent.robots.robot_spec import RobotSpec, RunConfig

from .metrics import finalize_run

SURFACE_ORDERS = (
    "nearest_to_camera",
    "farthest_from_camera",
    "narrowest",
    "widest",
    "leftmost",
    "rightmost",
)


def _system(variables: dict[str, Any]) -> str:
    if variables and variables.get("mock_vision"):
        qualifiers = [
            f"The stated {role} tie breaker for similar colors is {variables['mock_' + role + '_order']}. "
            for role in ("source", "target")
            if variables.get("mock_" + role + "_order")
        ]
        count = variables.get("mock_transfers", 1)
        sequence = ""
        if count == "compose":
            opening = (
                "Use the supplied initial view. "
                if variables.get("mock_initial_view")
                else "Call look first. "
            )
            return (
                "Control a simulated tabletop. Make exactly one tool call per response. "
                + opening
                + "Use only full refs from the latest objects. Never guess absent or ambiguous roles. "
                "For relative motion call act with every direction in order in a single path per grasp. "
                "Keep turns and return segments separate. Use lift then lower to change height. "
                "surface_base_mm is the observed surface in XYZ (right, image top, lift). "
                'To match one coordinate use exactly one entry in act, {"align":"x","target_ref":"<ref>"} '
                'or {"align":"y","target_ref":"<ref>"}. This moves only that axis. '
                "Never add or calculate a distance for an alignment. A landmark may be a piece or a box. "
                "Do not put anything inside it unless asked. Use direction entries only for requested displacements. "
                "If the required path is blocked, finish stuck. Do not repeat a rejected path or invent a detour. "
                "guide_max_mm is the maximum allowed distance in each permitted direction. "
                "If the requested path exceeds a limit, finish stuck immediately. Never shorten it or move first. "
                "Only use place_object for inside, left_of or right_of. A guided object cannot be lifted. "
                "Each completed action expires all refs. Check returned fresh objects or call look again. "
                + "".join(qualifiers)
                + "Finish with status success when every requested action has been verified. Never repeat it."
            )
        if count == "auto":
            sequence = (
                "Infer the complete sequence of placement relations from the user task. "
                "Pass the same full ordered relations list on every place_object call. "
                "Each call executes one pending step. Use fresh refs from look for every step. "
            )
        elif count == "stepwise":
            sequence = (
                "Work through the user instruction one transfer at a time. "
                "Check which steps have actually been verified. If another step is needed, "
                "use a fresh look unless new objects were returned. Every transfer expires all refs. "
            )
        elif count > 1:
            sequence = (
                f"The task requires {count} transfers in order. Only verified transfers count. "
                "Every transfer expires all refs. Use look for the next step unless fresh objects were returned. "
            )
        opening = (
            "The first message includes a fresh look. Check both requested roles before acting. "
            "If either requested role has no unique ref, use finish with status stuck and ask for clarification. "
            "If the initial observation failed, call look. "
            if variables.get("mock_initial_view")
            else "Use look first. "
        )
        return (
            f"Control a simulated tabletop. Make exactly one tool call per response. {opening}"
            "Letters mark objects in the overhead image. "
            "Each result containing objects is a fresh view. Use its full refs directly. "
            "Only a graspable can be picked. "
            "Use place_object for one transfer. Inside requires a container. Left and right are image "
            "directions relative to the named landmark. In surface_xyz_mm, x increases right, "
            "y down, and smaller z means closer to the camera. Visible spans are in mm. "
            "If a comparison is supplied, use its refs. A null value means no clear winner. "
            "If similar_color_count is above one for the requested role and no user tie breaker is "
            "given, finish with status stuck without moving. Never guess between ambiguous tracks. "
            + "".join(qualifiers)
            + sequence
            + "After all requested transfers are verified finish with status success. Never repeat a completed transfer."
        )
    if variables and variables.get("backend") == "mock":
        return (
            "You control a Cartesian simulator. Make exactly one tool call per response, including the last. "
            "For a placement, first call inspect_pick_place. Compare BOTH requested roles with the returned IDs. "
            "Only a generic role can use a sole candidate by default. Never substitute a different item or color. "
            "If either requested role is absent or ambiguous call finish(status='stuck') without moving. "
            "For a match call run_pick_place with the registered IDs and side left. It already plans, grasps, "
            "places, checks the result, withdraws and returns to the initial pose. "
            "Native arm, gripper and camera tools cannot operate this simulation. "
            "Use observe_scene for position or state questions. Use prepare_pick_place only for an explicit preview. "
            "After all requested actions are verified call finish(status='success', assessment='executor'). "
            "If execution fails stop and finish stuck. Never replace finish with a text answer."
        )
    perception = (
        "Use get_rgbd_view for native pixels. Include queries for known colors to measure both roles "
        "immediately, or batch them later in find_object or measure_rgbd on that frame. "
        "For two or more surfaces use compare=true to get depth, width and horizontal extremes. "
        "An unavailable comparison or null winner cannot resolve a tie. "
        "With compare=true, check base_link_preview.available for read-only surface points. "
        "They cannot substitute for registered grasp poses. "
        "Check stale and each status. Recheck advancing views with refine_object. "
        "Optical surface offsets and unsigned long axes cannot authorize motion. "
        "Candidate IDs are separate from registered scene IDs. "
        if variables and variables.get("rgbd")
        else ""
    )
    if variables and variables.get("sam3"):
        perception += (
            "For text or multicolor objects, segment_object queries local SAM3 on "
            "that view. Its top mask is a hypothesis, not proof of identity. "
        )
    return (
        perception
        + "Control G1 with registered tools. Read observe_scene and inspect get_camera_frame "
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
        "In mock scenes only, run_pick_place can bind each omitted role if it is unique. "
        "Use inspect_pick_place to list registered object and target IDs. Never choose "
        "among ambiguous roles without task evidence. Use run_pick_place only for the "
        "mock fixture or a configured automatic grasp/place "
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
    parser.add_argument(
        "--g1-mock-scene", type=Path, help="Synthetic scene JSON, mock backend only"
    )
    parser.add_argument(
        "--g1-mock-vision",
        choices=("image", "rgbd", "ranked", "described"),
        help="Expose look, place_object and finish on a colored simulation. Compose also enables act",
    )
    parser.add_argument(
        "--g1-mock-source-order",
        choices=SURFACE_ORDERS,
        help="User tie breaker for similar sources",
    )
    parser.add_argument(
        "--g1-mock-target-order",
        choices=SURFACE_ORDERS,
        help="User tie breaker for similar targets",
    )
    parser.add_argument(
        "--g1-mock-transfers",
        type=lambda value: (
            value if value in ("auto", "stepwise", "compose") else int(value)
        ),
        default=1,
        help="Visual mock only. Use 1-4, auto for an upfront plan, stepwise for open-ended decisions or compose for paths and placements",
    )
    parser.add_argument(
        "--g1-mock-initial-view",
        action="store_true",
        help="Provide a fresh look before the first non-interactive visual mock API request",
    )
    parser.add_argument(
        "--g1-mock-refresh",
        action="store_true",
        help="Attach a fresh view after a nonfinal transfer or stale-scene rejection",
    )
    parser.add_argument(
        "--g1-mock-fault",
        help="Inject a registered mock-only executor condition, such as grasp_miss",
    )
    parser.add_argument("--g1-perception", type=Path)
    parser.add_argument("--g1-no-cameras", action="store_true")
    parser.add_argument(
        "--g1-rgbd",
        action="store_true",
        help="Subscribe to depth and expose read-only RGB-D view, search and measurement",
    )
    parser.add_argument("--g1-instruction")
    parser.add_argument(
        "--g1-image-budget",
        type=int,
        help="API planner only. Keep the latest tool image at 1, or the first and most recent images at 2+",
    )
    parser.add_argument(
        "--g1-eval-label",
        help="Group offline ablations by this label without changing the planner prompt",
    )
    parser.add_argument(
        "--g1-sam3-port",
        type=int,
        help="Opt in to an existing SAM3 HTTP service on 127.0.0.1 (requires --g1-rgbd)",
    )


def _validate_args(args: argparse.Namespace) -> None:
    if args.g1_mock_initial_view and (
        not args.g1_mock_vision
        or getattr(args, "planner", "api") != "api"
        or getattr(args, "interactive", False)
    ):
        raise ValueError(
            "--g1-mock-initial-view needs a non-interactive visual mock API task"
        )
    if (
        args.g1_mock_refresh or args.g1_mock_fault == "swap_once"
    ) and not args.g1_mock_vision:
        raise ValueError("Automatic refresh and swap_once require --g1-mock-vision")
    if (
        args.g1_mock_source_order or args.g1_mock_target_order
    ) and args.g1_mock_vision not in ("rgbd", "ranked", "described"):
        raise ValueError("Spatial tie breakers require a metric mock view")
    if (
        args.g1_mock_transfers not in ("auto", "stepwise", "compose")
        and not 1 <= args.g1_mock_transfers <= 4
    ) or (args.g1_mock_transfers != 1 and not args.g1_mock_vision):
        raise ValueError(
            "--g1-mock-transfers accepts 1-4, auto, stepwise or compose and requires a visual mock task for sequences"
        )
    if args.g1_mock_transfers == "compose" and args.g1_mock_vision != "described":
        raise ValueError("compose requires --g1-mock-vision described")
    if args.g1_mock_vision and (
        args.g1_backend != "mock"
        or not args.g1_mock_scene
        or args.g1_no_cameras
        or args.g1_rgbd
        or args.g1_geometry
        or args.g1_perception
        or getattr(args, "no_images", False)
        or not (args.g1_instruction or "").strip()
    ):
        raise ValueError(
            "--g1-mock-vision requires a mock scene, an instruction and images, without native options"
        )
    if args.g1_image_budget is not None and (
        args.g1_image_budget < 1
        or getattr(args, "no_images", False)
        or getattr(args, "planner", "api") != "api"
    ):
        raise ValueError(
            "--g1-image-budget needs a positive limit and an image-enabled API planner"
        )
    if args.g1_mock_scene is not None and args.g1_backend != "mock":
        raise ValueError("--g1-mock-scene can only be used with the mock backend")
    if args.g1_mock_fault is not None and args.g1_backend != "mock":
        raise ValueError("--g1-mock-fault can only be used with the mock backend")
    if args.g1_rgbd and (args.g1_no_cameras or args.g1_backend == "mock"):
        raise ValueError("--g1-rgbd requires a native G1 backend with cameras")
    if args.g1_sam3_port is not None and (
        not args.g1_rgbd or not 1 <= args.g1_sam3_port <= 65535
    ):
        raise ValueError("--g1-sam3-port requires --g1-rgbd and a port in [1, 65535]")


def _parse_config(args: argparse.Namespace) -> RunConfig:
    output = Path(args.output_dir or "logs/g1").resolve()
    instruction = args.g1_instruction
    if instruction is None:
        instruction = (
            "Place the only graspable object in the only container using the left arm and withdraw. "
            "If the roles are ambiguous, stop and request clarification."
            if args.g1_backend == "mock"
            else "Observe the current scene and report available capabilities without motion."
        )
    scenario = hashlib.sha256(instruction.encode("utf-8"))
    mock_scene = args.g1_mock_scene
    if args.g1_backend == "mock" and mock_scene is None:
        mock_scene = args.g1_project / "config/mock_scene.json"
    for path in (mock_scene, args.g1_geometry, args.g1_perception):
        scenario.update(b"\0")
        if path is not None:
            scenario.update(hashlib.sha256(path.read_bytes()).digest())
    visual_task = {
        "mock_initial_view": args.g1_mock_initial_view,
        "mock_source_order": args.g1_mock_source_order,
        "mock_target_order": args.g1_mock_target_order,
        "mock_transfers": args.g1_mock_transfers,
    }
    if (
        args.g1_mock_source_order
        or args.g1_mock_target_order
        or args.g1_mock_transfers != 1
    ):
        scenario.update(
            f"\0{args.g1_mock_source_order or ''}\0{args.g1_mock_target_order or ''}\0{args.g1_mock_transfers}".encode()
        )
    return RunConfig(
        recipe_tag="g1_task",
        output_dir=output,
        prompt_vars={
            **visual_task,
            "backend": args.g1_backend,
            "instruction": instruction,
            "mock_vision": args.g1_mock_vision,
            "rgbd": args.g1_rgbd,
            "sam3": args.g1_sam3_port is not None,
        },
        task_desc={
            **visual_task,
            "backend": args.g1_backend,
            "mock_vision": args.g1_mock_vision,
            "mock_fault": args.g1_mock_fault,
            "mock_refresh": args.g1_mock_refresh,
            "instruction": instruction,
            "rgbd": args.g1_rgbd,
            "sam3": args.g1_sam3_port is not None,
            "run_id": uuid.uuid4().hex,
            "scenario_key": scenario.hexdigest(),
            "interactive": getattr(args, "interactive", False),
            "evaluation_label": args.g1_eval_label,
            "tool_image_budget": args.g1_image_budget,
            "max_tokens": getattr(args, "max_tokens", None),
            "no_images": getattr(args, "no_images", None),
            "cameras": args.g1_backend != "mock" and not args.g1_no_cameras,
        },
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
    _validate_args(args)
    project = args.g1_project.resolve()
    # Import only the SDK-free bridge in this interpreter. Native dependencies
    # stay in the owned robot Python subprocess.
    if str(project / "src") not in sys.path:
        sys.path.insert(0, str(project / "src"))
    from gpt_g1.agent_client import ServiceClient

    sam3 = None
    if args.g1_sam3_port is not None:
        from rpent.robots.components.sam3_client import Sam3Client
        from rpent.utils.rpc import make_rpc_client

        sam3 = Sam3Client(
            make_rpc_client(f"http://127.0.0.1:{args.g1_sam3_port}"), timeout_s=15
        )
    client = ServiceClient(
        project,
        output_dir / "executor",
        backend=args.g1_backend,
        mock_scene=args.g1_mock_scene,
        mock_vision=args.g1_mock_vision,
        mock_source_order=args.g1_mock_source_order,
        mock_target_order=args.g1_mock_target_order,
        mock_fault=args.g1_mock_fault,
        python=args.g1_python,
        cameras=not args.g1_no_cameras,
        rgbd=args.g1_rgbd,
        geometry=args.g1_geometry,
        perception=args.g1_perception,
    )
    return [client], {
        "client": client,
        "output_dir": output_dir,
        "rgbd": args.g1_rgbd,
        "sam3": sam3,
    }


def get_robot_spec() -> RobotSpec:
    """Return G1's existing-registry descriptor; startup never resets hardware."""
    return RobotSpec(
        name="g1",
        prompts=PromptBundle(system=_system, user=_user),
        add_cli_args=_add_cli_args,
        validate_args=_validate_args,
        parse_config=_parse_config,
        init_runtime=_init_runtime,
        prepare_memory=_prepare_memory,
        finalize_run=finalize_run,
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
        run_id=config.task_desc.get("run_id"),
        mock_vision=config.task_desc.get("mock_vision"),
        mock_instruction=config.task_desc.get("instruction")
        if config.task_desc.get("backend") == "mock"
        and (
            not config.task_desc.get("mock_vision")
            or config.task_desc.get("mock_transfers") == "compose"
        )
        and not config.task_desc.get("interactive")
        else None,
        mock_transfers=config.task_desc.get("mock_transfers", 1),
        mock_initial_view=config.task_desc.get("mock_initial_view", False),
        mock_refresh=config.task_desc.get("mock_refresh", False),
        tool_image_budget=config.task_desc.get("tool_image_budget"),
        rgbd=runtime_kwargs.get("rgbd", False),
        sam3=runtime_kwargs.get("sam3"),
        output_dir=config.output_dir,
        dashboard_events=dashboard_events,
        memory=MemoryManager(
            root=config.prompt_vars.get(
                "memory_dir", config.output_dir / "rpent_memory"
            )
        ),
    )
