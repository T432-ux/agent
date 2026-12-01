"""Small typed tool surface, usable without shell/code-generation privileges."""
from __future__ import annotations

import copy
from .agent_contracts import AgentError, SKILL_ID, fields
from .agent_memory import MemoryStore
from .agent_runtime import AgentRuntime
from .agent_skill import STAGES


def _schema(properties, required=None):
    return {"type": "object", "properties": properties, "required": list(properties) if required is None else required,
            "additionalProperties": False}


ID = {"type": "string", "pattern": "^[A-Za-z0-9_.-]{1,128}$"}
CONSTRAINTS = _schema({
    "allowed_parts": {"type": "array", "items": {"enum": ["left_arm", "left_gripper"]},
                      "minItems": 2, "maxItems": 2, "uniqueItems": True},
    "return_to_start": {"type": "boolean"},
    "verification_attempts": {"type": "integer", "minimum": 1, "maximum": 5},
    "action_timeout_s": {"type": "number", "minimum": .02, "maximum": 30},
    "plan_ttl_s": {"type": "number", "minimum": .01, "maximum": 120}},
    ["allowed_parts", "return_to_start"])

TOOL_SCHEMAS = [
    {"name": "list_skills", "description": "List supported skills and actual validation scope", "input_schema": _schema({})},
    {"name": "observe_scene", "description": "Get one timestamped current synthetic scene", "input_schema": _schema({})},
    {"name": "prepare_skill", "description": "Resolve geometry and prepare a bound simulation plan without execution",
     "input_schema": _schema({"skill_id": {"enum": [SKILL_ID]}, "object_id": ID, "target_id": ID,
                              "observation_id": ID, "constraints": CONSTRAINTS})},
    {"name": "start_skill", "description": "Enqueue a prepared plan exactly once per request ID; returns immediately",
     "input_schema": _schema({"plan_id": ID, "request_id": ID})},
    {"name": "get_task_status", "description": "Read durable status; no motion", "input_schema": _schema({"execution_id": ID})},
    {"name": "cancel_task", "description": "Request cancellation; terminal event records stop result",
     "input_schema": _schema({"execution_id": ID})},
    {"name": "wait_for_events", "description": "Local UI event subscription; do not poll through the model",
     "input_schema": _schema({"execution_id": ID, "after_seq": {"type": "integer", "minimum": 0},
                              "timeout_s": {"type": "number", "minimum": 0, "maximum": 30}}, [])},
    {"name": "search_memory", "description": "Read scoped candidate experience; never certifies hardware readiness",
     "input_schema": _schema({"skill_id": ID, "validation_scope": {"enum": ["simulation_only", "hardware_observation_only"]}}, ["skill_id"])}]


class AgentTools:
    def __init__(self, runtime: AgentRuntime):
        self.runtime = runtime
        self.memory = MemoryStore(runtime.data_dir / "memory")
        self.schemas = copy.deepcopy(TOOL_SCHEMAS)
        if runtime._g1:
            from .g1_skill import SKILL_IDS
            for descriptor in self.schemas:
                if descriptor["name"] == "observe_scene":
                    descriptor["description"] = "Read cached G1 feedback and perception metadata without motion"
                elif descriptor["name"] == "prepare_skill":
                    descriptor["description"] = "Prepare finite G1 joint, link-pose, gripper or motion-mode actions; no execution or camera calibration required"
                    descriptor["input_schema"] = _schema({"skill_id": {"enum": list(SKILL_IDS)}, "observation_id": ID,
                        "steps": {"type": "array", "items": {"type": "object"}, "minItems": 1, "maxItems": 32},
                        "constraints": _schema({"allowed_parts": {"type": "array", "items": {"enum": ["left_arm", "left_gripper", "right_arm", "right_gripper"]}},
                                                "plan_ttl_s": {"type": "number"},
                                                "trajectory_timing": {"enum": ["conservative", "bounded_subdivision", "scurve"]}}, ["allowed_parts"])})
            self.schemas.extend([
                {"name": "get_arm_pose", "description": "Read the selected URDF link7 pose in base_link and current joints",
                 "input_schema": _schema({"side": {"enum": ["left", "right"]}})},
                {"name": "get_camera_frame", "description": "Save one cached camera frame and return its artifact metadata",
                 "input_schema": _schema({"camera": ID})},
                {"name": "get_rgbd_frame", "description": "Save fresh source-matched native RGB and raw depth; does not certify units or spatial registration",
                 "input_schema": _schema({"camera": {"enum": ["head", "hand_left", "hand_right"]},
                                           "include_preview": {"type": "boolean"}}, ["camera"])},
                {"name": "rgbd_status", "description": "Read actual RGB/depth availability and pairing without moving or reconfiguring cameras",
                 "input_schema": _schema({})},
                {"name": "arm_video_recording", "description": "Prepare three camera videos; capture starts with the first actuator command",
                 "input_schema": _schema({"directory": {"type": "string"}, "task": {"type": "string"},
                                          "fps": {"type": "integer", "minimum": 1, "maximum": 30}}, ["directory", "task"])},
                {"name": "video_recording_status", "description": "Read recording health and frame counts", "input_schema": _schema({})},
                {"name": "stop_video_recording", "description": "Finalize three videos without moving the robot", "input_schema": _schema({})},
                {"name": "prepare_manipulation", "description": "Compile current calibrated scene geometry into a feedback-driven pick/place plan; no execution",
                 "input_schema": _schema({"observation_id": ID, "object_id": ID, "target_id": ID, "side": {"enum": ["left", "right"]}})},
                {"name": "geometry_status", "description": "Read missing calibration, tracking and collision prerequisites", "input_schema": _schema({})}])
        self.schemas.append({"name": "export_episode", "description": "Read the terminal execution evidence for evaluation",
                             "input_schema": _schema({"execution_id": ID})})
        if runtime._native and not runtime._g1:
            self.schemas = copy.deepcopy(runtime._engine.TOOL_SCHEMAS)
            return
        search = next(s for s in self.schemas if s["name"] == "search_memory")["input_schema"]
        search["properties"]["identity"] = {"type": "object"}
        search["properties"]["validation_scope"]["enum"].extend(["fake_transport", "hardware_control"])

    def dispatch(self, name: str, arguments: dict) -> dict:
        try:
            descriptor = next((s for s in self.schemas if s["name"] == name), None)
            if descriptor is None:
                raise AgentError("unknown_tool", "Tool is not registered")
            schema = descriptor["input_schema"]
            required = set(schema["required"])
            fields(arguments, required, set(schema["properties"]) - required)
            if name == "list_skills":
                result = [{"skill_id": SKILL_ID, "stages": list(STAGES),
                           "validation_scope": "simulation_only", "hardware_execution_ready": False}]
                if self.runtime._g1:
                    from .g1_skill import SKILL_IDS
                    result = [{"skill_id": skill, "validation_scope": self.runtime.backend.execution_scope,
                               "hardware_execution_ready": False, "can_command": self.runtime.backend.can_command} for skill in SKILL_IDS]
                elif self.runtime._native:
                    result = [{"skill_id": skill, "validation_scope": self.runtime.backend.execution_scope,
                               "hardware_execution_ready": False, "can_command": self.runtime.backend.can_command}
                              for skill in self.runtime._engine.SKILL_IDS]
            elif name == "prepare_skill":
                result = self.runtime.prepare_skill(arguments)
            elif name == "get_camera_frame":
                result = self.runtime.backend.save_camera_frame(arguments["camera"], self.runtime.data_dir / "frames")
            elif name == "get_rgbd_frame":
                result = self.runtime.backend.save_rgbd_frame(arguments["camera"], self.runtime.data_dir / "rgbd",
                    include_preview=arguments.get('include_preview', True))
            elif name == "rgbd_status":
                result = self.runtime.backend.rgbd_status()
            elif name in {'arm_video_recording', 'video_recording_status', 'stop_video_recording'}:
                result = getattr(self.runtime.backend, name)(**arguments)
            elif name == "get_arm_pose":
                result = self.runtime.backend.arm_pose(arguments["side"])
            elif name == "geometry_status":
                result = self.runtime.backend.geometry_status()
                transport = self.runtime.backend.transport
                result["transport"] = {"can_command": transport.can_command,
                    "command_publishers_created": getattr(transport, "publisher_count", None),
                    "commands_sent": getattr(transport, "command_count", None)}
            elif self.runtime._native and not self.runtime._g1 and name in {
                    'plan_arm_pose', 'localize_rgbd_pixel', 'assess_gripper_state'}:
                result = getattr(self.runtime.backend, name)(**arguments)
            elif name == "prepare_manipulation":
                result = self.runtime.prepare_manipulation(**arguments)
            elif name == "search_memory":
                result = self.memory.search(**arguments)
            else:
                result = getattr(self.runtime, name)(**arguments)
            return {"ok": True, "result": result}
        except AgentError as exc:
            return {"ok": False, "error": exc.payload()}
        except (TypeError, ValueError, KeyError, OSError) as exc:
            return {"ok": False, "error": {"code": "invalid_input_or_artifact", "message": str(exc)}}
