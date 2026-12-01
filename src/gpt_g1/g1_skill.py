"""Finite feedback-confirmed joint/gripper sequences for the G1 backend."""
from __future__ import annotations

import copy
from dataclasses import asdict, dataclass
import time
import uuid

from .agent_contracts import AgentError, fields, identifier, number
from .agent_trajectory import interpolate, interpolate_scurve
from .g1_feedback import arm_positions

SKILL_IDS = ("g1.sequence.left.v1", "g1.sequence.right.v1")


@dataclass(frozen=True)
class SequenceConstraints:
    allowed_parts: tuple
    plan_ttl_s: float = 30
    trajectory_timing: str = "conservative"


@dataclass(frozen=True)
class SequenceRequest:
    skill_id: str
    observation_id: str
    steps: tuple
    constraints: SequenceConstraints


@dataclass(frozen=True)
class SequencePlan:
    plan_id: str
    session_id: str
    request: SequenceRequest
    world: object
    created_monotonic_s: float
    actions: tuple
    side: str
    manipulation: dict | None = None
    base_positions: dict | None = None

    def summary(self):
        return {"schema_version": "g1-agent-v1", "plan_id": self.plan_id, "session_id": self.session_id,
                "request": asdict(self.request), "identity": self.world.identity,
                "world_binding": self.world.binding(), "validation_scope": self.world.validation_scope,
                "feasible": True, "hardware_execution_ready": False,
                "result_kind": "verified_pick_place" if self.manipulation else "finite_actuator_sequence_not_object_task",
                "manipulation": self.manipulation,
                "coordinate_frame": "base_link", "joint_unit": "radian",
                "actions": [{"step": step, "path": path.summary() if path else None} for step, path in self.actions],
                "hardware_gaps": ["physical_tracking_and_stop_validation", "scene_and_installed_tool_collision_validation"]}


def parse_request(payload):
    fields(payload, {"skill_id", "observation_id", "steps", "constraints"})
    if payload["skill_id"] not in SKILL_IDS:
        raise AgentError("unknown_skill", "The G1 backend currently accepts finite sequence skills")
    identifier(payload["observation_id"], "observation_id")
    side = payload["skill_id"].split(".")[2]
    constraint = fields(payload["constraints"], {"allowed_parts"}, {"plan_ttl_s", "trajectory_timing"})
    timing = constraint.get("trajectory_timing", "conservative")
    if not isinstance(timing, str) or timing not in {"conservative", "bounded_subdivision", "scurve"}:
        raise AgentError("invalid_request", "Unknown trajectory timing policy")
    parts = constraint["allowed_parts"]
    if not isinstance(parts, list) or not parts or any(p not in [f"{side}_arm", f"{side}_gripper"] for p in parts):
        raise AgentError("invalid_scope", "Parts must match the selected arm/gripper")
    steps = payload["steps"]
    if not isinstance(steps, list) or not 1 <= len(steps) <= 32:
        raise AgentError("invalid_request", "Expected 1..32 finite steps")
    for step in steps:
        fields(step, {"kind"}, {"waypoints_rad", "delta_xyz_m", "delta_rpy_rad", "target_normalized", "expected_raw", "timeout_s", "requires", "predicate", "object_id", "target_id", "calibration_id", "trajectory_timing", "start_not_after_s"})
        kind = step["kind"]
        keys = {"joint_path": {"waypoints_rad"}, "cartesian_delta": {"delta_xyz_m"},
                "gripper": {"target_normalized"}, "resume_motion": set(), "stop_motion": set(),
                "verify": {"predicate", "object_id", "target_id", "calibration_id"}}
        if kind in keys:
            optional = {"verify": {"target_id"}, "gripper": {"expected_raw"}, "cartesian_delta": {"delta_rpy_rad"}}
            path_options = {"trajectory_timing", "start_not_after_s"} if kind in {"joint_path", "cartesian_delta"} else set()
            fields(step, {"kind"} | (keys[kind] - {"target_id"}), {"timeout_s", "requires"} | optional.get(kind, set()) | path_options)
            if 'trajectory_timing' in step and step['trajectory_timing'] not in ('conservative', 'bounded_subdivision', 'scurve'):
                raise AgentError('invalid_request', 'Unknown per-step trajectory timing')
            if 'start_not_after_s' in step:
                number(step['start_not_after_s'], 'start_not_after_s', 0, float('inf'))
        if kind in {"joint_path", "cartesian_delta", "resume_motion", "stop_motion"}:
            if f"{side}_arm" not in parts:
                raise AgentError("invalid_scope", "Motion requires the selected arm in allowed_parts")
            if kind == "cartesian_delta":
                for key in ("delta_xyz_m", "delta_rpy_rad"):
                    vector = step.get(key, [0, 0, 0])
                    if not isinstance(vector, list) or len(vector) != 3:
                        raise AgentError("invalid_request", f"{key} requires three finite values")
                    for value in vector:
                        number(value, key, -float("inf"), float("inf"))
        elif kind == "gripper":
            if f"{side}_gripper" not in parts:
                raise AgentError("invalid_scope", "Gripper is not in the allowed parts")
            number(step.get("target_normalized"), "target_normalized", 0, 1)
            interval = step.get("expected_raw")
            if interval is not None:
                if not isinstance(interval, list) or len(interval) != 2:
                    raise AgentError("invalid_request", "expected_raw requires a measured feedback interval")
                low, high = (number(v, "expected_raw", 0, 130) for v in interval)
                if low > high or high-low > 5:
                    raise AgentError("invalid_request", "Invalid or uninformative raw target interval")
        elif kind != "verify":
            raise AgentError("invalid_request", "Unknown sequence step")
        number(step.get("timeout_s", 4), "timeout_s", .05, 30)
        guards = step.get("requires", [])
        if not isinstance(guards, list):
            raise AgentError("invalid_request", "requires must be a list of detector requirements")
        for guard in guards + ([step] if kind == "verify" else []):
            if not isinstance(guard, dict) or guard.get("predicate") not in {"grasp", "supported", "released", "placement"}:
                raise AgentError("invalid_request", "Unsupported detector predicate")
            for key in ("object_id", "calibration_id"):
                identifier(guard.get(key), key)
            if guard.get("target_id") is not None:
                identifier(guard["target_id"], "target_id")
    return SequenceRequest(payload["skill_id"], payload["observation_id"], tuple(copy.deepcopy(steps)),
                           SequenceConstraints(tuple(parts), number(constraint.get("plan_ttl_s", 30), "plan_ttl_s", .01, 120), timing))


def prepare(request, world, session_id, *, backend):
    world.require_fresh(time.monotonic())
    side = request.skill_id.split(".")[2]
    current = None
    base_positions = None
    actions = []
    for step in request.steps:
        path = None
        if step["kind"] in {"joint_path", "cartesian_delta"}:
            if current is None:
                current = arm_positions(world.state, side)
            if 'start_not_after_s' in step:
                positions = backend.kinematics.positions_from_state(world.state)
                base_positions = {name: positions[name] for name in ('idx01_body_joint1', 'idx02_body_joint2')}
            limits = backend.kinematics.limits(side)
            if step["kind"] == "cartesian_delta":
                import numpy as np
                from scipy.spatial.transform import Rotation
                backend.cache.snapshot(("arms", "waist"))
                positions = backend.kinematics.positions_from_state(world.state)
                base_positions = {name: positions[name] for name in ("idx01_body_joint1", "idx02_body_joint2")}
                positions.update(zip(backend.kinematics.names[side], current))
                target = backend.kinematics.forward(positions)[f"arm_{side}_link7"].copy()
                target[:3, 3] += step["delta_xyz_m"]
                target[:3, :3] = Rotation.from_euler("xyz", step.get("delta_rpy_rad", [0, 0, 0])).as_matrix() @ target[:3, :3]
                waypoints = [backend.kinematics.inverse(target, positions, side, np.eye(4), seed=current).tolist()]
            else:
                waypoints = step["waypoints_rad"]
            if not isinstance(waypoints, list) or not waypoints or any(not isinstance(p, list) or len(p) != 7 for p in waypoints):
                raise AgentError("invalid_request", "Each waypoint must contain seven joint angles in radians")
            timing = step.get('trajectory_timing', request.constraints.trajectory_timing)
            factory=interpolate_scurve if timing=='scurve' else interpolate
            path = factory([current] + waypoints, coordinate_unit="radian", **backend.motion_limits)
            if timing == "bounded_subdivision":
                path = path.tightened()
            # The monotone interpolation stays within each coordinate's knot range.
            if any(not low <= value <= high for point in path.waypoints for value, low, high in zip(point, *limits)):
                raise AgentError("joint_limit", "Waypoint violates URDF limits")
            current = path.waypoints[-1]
        actions.append((step, path))
    return SequencePlan("plan_" + uuid.uuid4().hex, session_id, request, world, time.monotonic(), tuple(actions), side,
                        base_positions=base_positions)


def validate_start(plan, current, backend=None):
    current.require_fresh(time.monotonic())
    if current.identity != plan.world.identity:
        raise AgentError("stale_plan", "Model/calibration identity changed")
    if any(path is not None for _, path in plan.actions):
        before, after = arm_positions(plan.world.state, plan.side), arm_positions(current.state, plan.side)
        if max(abs(a-b) for a, b in zip(before, after)) > .01:
            raise AgentError("stale_plan", "Measured starting joints changed beyond 0.01 rad")
    if plan.base_positions:
        validate_base(plan, backend)


def validate_base(plan, backend):
    state = backend.cache.snapshot(("waist",))
    positions = backend.kinematics.positions_from_state(state)
    if any(abs(positions[name] - value) > (.001 if name == "idx01_body_joint1" else .01)
           for name, value in plan.base_positions.items()):
        raise AgentError("stale_plan", "Waist pose changed after Cartesian planning")


def execute(plan, backend, cancel, emit):
    def require(guard):
        return backend.evidence.require(guard["predicate"], guard["object_id"], guard.get("target_id"), guard["calibration_id"])
    for index, (step, path) in enumerate(plan.actions):
        if cancel.is_set():
            raise AgentError("cancelled", "Cancelled before the next sequence step")
        stage = f"{index+1}_{step['kind']}"
        emit("stage_started", {"stage": stage})
        def guards():
            if plan.base_positions:
                validate_base(plan, backend)
            for guard in step.get("requires", []):
                require(guard)
        guards()
        emit("command_requested", {"action": stage})
        if path:
            options = {'start_not_after_s': step['start_not_after_s']} if 'start_not_after_s' in step else {}
            backend.move(plan.side, path, step.get("timeout_s", 4), cancel, emit, guards, **options)
        elif step["kind"] == "gripper":
            backend.gripper(plan.side, step["target_normalized"], step.get("expected_raw"), step.get("timeout_s", 4), cancel, emit)
        elif step["kind"] == "resume_motion":
            backend.resume_motion(plan.side, step.get("timeout_s", 4), cancel, emit)
        elif step["kind"] == "stop_motion":
            backend.request_stop(plan.side, cancel, emit)
        else:
            deadline = backend.cache.clock() + step.get("timeout_s", 4)
            while True:
                if cancel.is_set():
                    raise AgentError("cancelled", "Cancelled while waiting for independent detector evidence")
                try:
                    evidence = require(step)
                    break
                except AgentError as exc:
                    if exc.code != "evidence_missing" or backend.cache.clock() >= deadline:
                        raise
                backend._wait(.02, cancel)
            emit("detector_verified", {"predicate": evidence.predicate, "source": evidence.source})
        emit("command_returned", {"action": stage})
        emit("stage_completed", {"stage": stage})
    if plan.manipulation:
        require({"predicate": "placement", **{k: plan.manipulation[k] for k in ("object_id", "target_id", "calibration_id")}})
    emit("task_verified", {"meaning": "pick_place_verified" if plan.manipulation else "finite_actuator_sequence_completed",
                           "object_task_success": True if plan.manipulation else None})
