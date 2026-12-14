"""Versioned, SDK-free contracts for the local skill runtime.

All geometry in this first implementation is explicitly simulation geometry.
No contract below converts a model link pose into a calibrated hardware TCP.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
import json
import math
import re
from typing import Any

SCHEMA_VERSION = "g1-agent-v1"
TERMINAL = frozenset({"completed", "failed", "cancelled", "interrupted"})
SKILL_ID = "pick_and_place.left.v1"
MOTION_ID = "mock.relative_motion.v1"
PLACEMENT_RELATIONS = ("inside", "left_of", "right_of")
METRIC_MOCK_VIEWS = ("rgbd", "ranked", "described")
MOCK_VIEWS = ("image", *METRIC_MOCK_VIEWS)
SURFACE_ORDERS = ("nearest_to_camera", "farthest_from_camera", "narrowest", "widest", "leftmost", "rightmost")


class AgentError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code

    def payload(self) -> dict:
        return {"code": self.code, "message": str(self)}


def identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", value):
        raise AgentError("invalid_request", f"{field} must be a short identifier")
    return value


def number(value: Any, field: str, low: float, high: float) -> float:
    if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
        raise AgentError("invalid_request", f"{field} must be finite and in [{low}, {high}]")
    return float(value)


def fields(value: Any, required: set[str], optional: set[str] | None = None) -> dict:
    if not isinstance(value, dict) or not required <= value.keys() or value.keys() - required - (optional or set()):
        raise AgentError("invalid_request", f"Expected fields {sorted(required)}; optional {sorted(optional or set())}")
    return value


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


@dataclass(frozen=True)
class Identity:
    robot_model: str = "mock_cartesian_robot.v1"
    tool_model: str = "mock_parallel_gripper.v1"
    camera_calibration: str = "synthetic_camera.v1"
    tcp_calibration: str = "synthetic_tcp.v1"
    coordinate_frame: str = "base_link"
    validation_scope: str = "simulation_only"


@dataclass(frozen=True)
class Guide:
    """A registered prismatic joint. The limits apply to the object's center in base_link."""
    axis: str
    limits_m: tuple[float, float]

    @classmethod
    def from_dict(cls, value, kind, position):
        fields(value, {"axis", "limits_m"})
        axis, limits = value["axis"], value["limits_m"]
        if (kind != "graspable" or axis not in ("x", "y")
                or not isinstance(limits, list) or len(limits) != 2):
            raise AgentError("invalid_scene", "A graspable guide needs an x or y axis and two limits")
        lo, hi = (number(v, "limits_m", -10, 10) for v in limits)
        if lo >= hi or not lo <= position["xy".index(axis)] <= hi:
            raise AgentError("invalid_scene", "Guide limits must enclose the initial coordinate")
        return cls(axis, (lo, hi))


@dataclass(frozen=True)
class Entity:
    entity_id: str
    kind: str
    position_m: tuple[float, float, float]
    size_m: tuple[float, float, float]
    guide: Guide | None = None
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True)
class WorldState:
    observation_id: str
    captured_monotonic_s: float
    captured_at: str
    source_sequence: int
    robot_revision: int
    scene_revision: int
    identity: Identity
    tcp_position_m: tuple[float, float, float]
    gripper_open: bool
    held_object_id: str | None
    entities: tuple[Entity, ...]

    def to_dict(self) -> dict:
        data = asdict(self)
        for row in data["entities"]:
            if row["guide"] is None:
                del row["guide"]
            if not row["aliases"]:
                del row["aliases"]
        return data

    def binding(self) -> str:
        value = self.to_dict()
        for key in ("observation_id", "captured_monotonic_s", "captured_at", "source_sequence"):
            del value[key]
        return digest(value)

    def entity(self, entity_id: str) -> Entity:
        for entity in self.entities:
            if entity.entity_id == entity_id:
                return entity
        raise AgentError("unknown_entity", f"No current entity: {entity_id}")

    def require_fresh(self, now: float, max_age_s: float = 2.0) -> None:
        age = now - self.captured_monotonic_s
        if not math.isfinite(age) or not 0 <= age <= max_age_s or self.source_sequence < 1:
            raise AgentError("stale_observation", "Scene/robot observation is stale or invalid")


@dataclass(frozen=True)
class Constraints:
    allowed_parts: tuple[str, ...] = ("left_arm", "left_gripper")
    return_to_start: bool = True
    verification_attempts: int = 3
    action_timeout_s: float = 5.0
    plan_ttl_s: float = 30.0

    @classmethod
    def from_dict(cls, value: dict) -> "Constraints":
        fields(value, {"allowed_parts", "return_to_start"},
               {"verification_attempts", "action_timeout_s", "plan_ttl_s"})
        parts = value["allowed_parts"]
        if (not isinstance(parts, list) or any(not isinstance(p, str) for p in parts)
                or sorted(parts) != ["left_arm", "left_gripper"]):
            raise AgentError("unsupported_scope", "This skill uses exactly left_arm and left_gripper")
        if type(value["return_to_start"]) is not bool:
            raise AgentError("invalid_request", "return_to_start must be boolean")
        attempts = value.get("verification_attempts", 3)
        if type(attempts) is not int or not 1 <= attempts <= 5:
            raise AgentError("invalid_request", "verification_attempts must be an integer in [1, 5]")
        return cls(tuple(parts), value["return_to_start"], attempts,
                   number(value.get("action_timeout_s", 5), "action_timeout_s", .02, 30),
                   number(value.get("plan_ttl_s", 30), "plan_ttl_s", .01, 120))


@dataclass(frozen=True)
class SkillRequest:
    skill_id: str
    object_id: str
    target_id: str
    observation_id: str
    constraints: Constraints
    relation: str = "inside"

    @classmethod
    def from_dict(cls, value: dict) -> "SkillRequest":
        fields(value, {"skill_id", "object_id", "target_id", "observation_id", "constraints"}, {"relation"})
        for name in ("skill_id", "object_id", "target_id", "observation_id"):
            identifier(value[name], name)
        if value["skill_id"] != SKILL_ID:
            raise AgentError("unknown_skill", f"Only {SKILL_ID} is registered")
        if value["object_id"] == value["target_id"]:
            raise AgentError("invalid_request", "Object and target must differ")
        relation = value.get("relation", "inside")
        if relation not in PLACEMENT_RELATIONS:
            raise AgentError("invalid_request", "Choose inside, left_of or right_of")
        return cls(value["skill_id"], value["object_id"], value["target_id"], value["observation_id"],
                   Constraints.from_dict(value["constraints"]), relation)


@dataclass(frozen=True)
class AxisAlignment:
    """Keep a measured landmark constraint separate from its rounded path delta."""
    step: int
    axis: str
    landmark_id: str

    def __post_init__(self):
        identifier(self.landmark_id, "landmark_id")
        if type(self.step) is not int or self.step < 1 or self.axis not in ("x", "y"):
            raise AgentError("invalid_path", "Align a numbered step to the x or y coordinate of a landmark")


@dataclass(frozen=True)
class MotionRequest:
    """A single bounded grasp episode, with deltas relative to the preceding waypoint."""
    object_id: str
    observation_id: str
    moves_mm: tuple[tuple[int, int, int], ...]
    alignments: tuple[AxisAlignment, ...] = ()
    skill_id: str = field(default=MOTION_ID, init=False)
    constraints: Constraints = field(default=Constraints(), init=False)

    def __post_init__(self):
        identifier(self.object_id, "object_id")
        identifier(self.observation_id, "observation_id")
        if not isinstance(self.moves_mm, tuple) or not 1 <= len(self.moves_mm) <= 8:
            raise AgentError("invalid_path", "Use 1 to 8 relative XYZ moves")
        height = 0
        for delta in self.moves_mm:
            if (not isinstance(delta, tuple) or len(delta) != 3
                    or any(type(x) is not int or abs(x) > 300 for x in delta) or not any(delta)):
                raise AgentError("invalid_path", "Use nonzero [dx,dy,dz] with integer mm in [-300,300]")
            height += delta[2]
            if not 0 <= height <= 300:
                raise AgentError("invalid_path", "Keep the object 0 to 300 mm above its support")
        if height:
            raise AgentError("unsupported_release", "Return to the original support height before release")
        if not isinstance(self.alignments, tuple):
            raise AgentError("invalid_path", "Alignment constraints must be immutable")
        last = 0
        for rule in self.alignments:
            if (not isinstance(rule, AxisAlignment) or not last < rule.step <= len(self.moves_mm)
                    or rule.landmark_id == self.object_id
                    or any(d for i, d in enumerate(self.moves_mm[rule.step - 1]) if i != "xy".index(rule.axis))):
                raise AgentError("invalid_path", "An alignment must move one axis toward a different landmark")
            last = rule.step


@dataclass(frozen=True)
class Feedback:
    sequence: int
    captured_monotonic_s: float
    tcp_position_m: tuple[float, float, float]
    gripper_open: bool
    held_object_id: str | None
    aligned: bool
    supported: bool
    released: bool
    inside_target: bool
    stable: bool
    fault: str | None = None

    def require_valid(self, now: float) -> None:
        age = now - self.captured_monotonic_s
        if not math.isfinite(age) or not 0 <= age <= .5 or self.sequence < 1:
            raise AgentError("stale_feedback", "Actuator/result feedback is stale")
        if self.fault:
            raise AgentError("backend_fault", self.fault)


@dataclass(frozen=True)
class Action:
    name: str
    kind: str
    path: Any = None
    require_hold: bool = False


@dataclass(frozen=True)
class PreparedPlan:
    plan_id: str
    session_id: str
    request: SkillRequest | MotionRequest
    world: WorldState
    created_monotonic_s: float
    actions: tuple[Action, ...]

    def summary(self) -> dict:
        return {"schema_version": SCHEMA_VERSION, "plan_id": self.plan_id,
                "session_id": self.session_id, "request": asdict(self.request),
                "world_binding": self.world.binding(), "identity": asdict(self.world.identity),
                "feasible": True, "validation_scope": "simulation_only",
                "hardware_execution_ready": False, "coordinate_frame": "base_link",
                "length_unit": "meter", "angle_unit": "radian",
                "initial_tcp_position_m": self.world.tcp_position_m,
                "initial_gripper_open": self.world.gripper_open,
                "actions": [{"name": a.name, "kind": a.kind, "require_hold": a.require_hold,
                             "path": a.path.summary() if a.path else None} for a in self.actions],
                "hardware_gaps": ["live_world_state", "verified_camera_and_tcp",
                                  "arm_ik_and_full_collision_planning", "physical_result_detectors",
                                  "validated_tracking_and_stop_backend"]}
