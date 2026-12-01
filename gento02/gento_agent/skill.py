from dataclasses import dataclass
import time
import uuid

from gpt_g1.agent_contracts import AgentError, fields, identifier, number
from .control import ControlError, require_feedback, validate_steps
from .gripper import validate_gripper_steps, require_gripper

SKILL_IDS = ('gento.joint_sequence.v1', 'gento.gripper_sequence.v1', 'gento.cartesian_sequence.v1')
EPISODE_SCHEMA = 'gento-actuator-episode-v1'

# Same generic tool protocol as G1; no G1 joint poses or gripper semantics.
from gpt_g1.agent_tool import ID, _schema, TOOL_SCHEMAS as COMMON_SCHEMAS
import copy
TOOL_SCHEMAS = [copy.deepcopy(s) for s in COMMON_SCHEMAS if s['name'] != 'search_memory']
for descriptor in TOOL_SCHEMAS:
    if descriptor['name'] == 'observe_scene':
        descriptor['description'] = 'Read Gento joint/controller feedback; no motion'
    if descriptor['name'] == 'prepare_skill':
        descriptor['description'] = 'Prepare bounded joint, model-tool offset or gripper actions without requiring camera/TCP calibration'
        descriptor['input_schema'] = _schema({'skill_id': {'enum': list(SKILL_IDS)}, 'observation_id': ID,
            'steps': {'type': 'array', 'minItems': 1, 'maxItems': 16, 'items': {'oneOf': [_schema({
                'side': {'enum': ['left', 'right']},
                'positions_rad': {'type': 'array', 'items': {'type': 'number'}, 'minItems': 7, 'maxItems': 7},
                'duration_s': {'type': 'number', 'minimum': .5, 'maximum': 15}}),
                _schema({'side': {'enum': ['left', 'right']},
                    'target_normalized': {'type': 'number', 'minimum': 0, 'maximum': 1},
                    'duration_s': {'type': 'number', 'minimum': .5, 'maximum': 15},
                    'completion': {'enum': ['target', 'settled']}}, ['side', 'target_normalized', 'duration_s']),
                _schema({'side': {'enum': ['left', 'right']},
                    'delta_xyz_m': {'type': 'array', 'items': {'type': 'number'}, 'minItems': 3, 'maxItems': 3},
                    'delta_rpy_rad': {'type': 'array', 'items': {'type': 'number'}, 'minItems': 3, 'maxItems': 3},
                    'duration_s': {'type': 'number', 'minimum': .5, 'maximum': 15}}, ['side', 'delta_xyz_m', 'duration_s'])]}},
            'constraints': _schema({'allowed_parts': {'type': 'array', 'minItems': 1, 'maxItems': 2,
                'uniqueItems': True, 'items': {'enum': ['left_arm', 'right_arm', 'left_gripper', 'right_gripper']}},
                'plan_ttl_s': {'type': 'number', 'minimum': 1, 'maximum': 120}}, ['allowed_parts'])})
TOOL_SCHEMAS.extend([
    {'name': 'geometry_status', 'description': 'Read official model coverage and unresolved physical calibration',
     'input_schema': _schema({})},
    {'name': 'localize_rgbd_pixel', 'description': 'Measure a surface point in the captured camera frame using installed librealsense',
     'input_schema': _schema({'capture_id': ID, 'pixel_uv': {'type': 'array', 'items': {'type': 'integer'}, 'minItems': 2, 'maxItems': 2}})},
    {'name': 'plan_arm_pose', 'description': 'Read-only local IK and collision preview for an official tool frame; produces no executable plan',
     'input_schema': _schema({'side': {'enum': ['left', 'right']},
         'position_m': {'type': 'array', 'items': {'type': 'number'}, 'minItems': 3, 'maxItems': 3},
         'quaternion_xyzw': {'type': 'array', 'items': {'type': 'number'}, 'minItems': 4, 'maxItems': 4}})},
    {'name': 'assess_gripper_state', 'description': 'Read measured motor feedback; do not equate motor arrival with finger contact',
     'input_schema': _schema({'side': {'enum': ['left', 'right']}, 'target_normalized': {'type': 'number', 'minimum': 0, 'maximum': 1}}, ['side'])},
    {'name': 'get_rgbd_frame', 'description': 'Capture finite RGB-D from one local RealSense by serial; camera mounting is unassigned',
     'input_schema': _schema({'camera': {'enum': ['261922074849', '262622300609']},
                             'include_preview': {'type': 'boolean'}}, ['camera'])},
    {'name': 'get_camera_frame', 'description': 'Read a fresh official Gento camera view, saving image and source timestamp',
     'input_schema': _schema({'camera': {'enum': ['head_left', 'head_right', 'wrist_left', 'wrist_right']}})},
    {'name': 'get_arm_pose', 'description': 'Actual Gento tool link FK in base_link; physical fingertip TCP is unverified',
     'input_schema': _schema({'side': {'enum': ['left', 'right']}})},
    {'name': 'export_episode', 'description': 'Export terminal task and stop evidence',
     'input_schema': _schema({'execution_id': ID})}])


@dataclass(frozen=True)
class Constraints:
    allowed_parts: tuple
    plan_ttl_s: float = 30


@dataclass(frozen=True)
class Request:
    skill_id: str
    observation_id: str
    steps: list
    constraints: Constraints


@dataclass(frozen=True)
class Plan:
    plan_id: str
    session_id: str
    request: Request
    world: object
    created_monotonic_s: float
    steps: tuple
    manipulation: object = None
    motion: object = None

    def summary(self):
        return {'plan_id': self.plan_id, 'session_id': self.session_id,
                'skill_id': self.request.skill_id, 'steps': list(self.steps),
                'angle_unit': 'radian', 'coordinate_frame': 'base_link',
                'validation_scope': 'bounded_gripper_control' if 'gripper' in self.request.skill_id else ('bounded_tool_pose_control' if self.motion else 'bounded_joint_control'), 'feasible': True,
                'hardware_execution_ready': False, 'collision_checked': bool(self.motion),
                'model_tool_motion': self.motion, 'camera_tcp_calibration_required': False,
                'controller_ready': self.world.state['arm_state'][:2] == [2, 2] and all(m in (1, 2) for m in self.world.state['arm_state'][:4]),
                'physical_motion_validated': False,
                'limits': ({'motor_step_rad': .15, 'motor_speed_rad_s': .12, 'motor_goal_tolerance_rad': .05}
                           if 'gripper' in self.request.skill_id else
                           {'step_rad': .05, 'excursion_rad': .15, 'speed_rad_s': .04}),
                'not_validated': ['full_collision_planning',
                            'camera_to_robot_extrinsics', 'gripper_contact_and_width_calibration']}


def parse_request(payload):
    fields(payload, {'skill_id', 'observation_id', 'steps', 'constraints'})
    if payload['skill_id'] not in SKILL_IDS:
        raise AgentError('unknown_skill', 'Choose a registered Gento sequence skill')
    identifier(payload['observation_id'], 'observation_id')
    constraints = payload['constraints']
    fields(constraints, {'allowed_parts'}, {'plan_ttl_s'})
    parts = constraints['allowed_parts']
    if not isinstance(parts, list) or not parts or any(p not in ('left_arm', 'right_arm', 'left_gripper', 'right_gripper') for p in parts):
        raise AgentError('unsupported_scope', 'Choose arm or gripper parts for the selected skill')
    ttl = number(constraints.get('plan_ttl_s', 30), 'plan_ttl_s', 1, 120)
    return Request(payload['skill_id'], payload['observation_id'], payload['steps'], Constraints(tuple(parts), ttl))


def prepare(request, world, session_id, backend):
    world.require_fresh(time.monotonic())
    motion = None
    try:
        if request.skill_id == 'gento.gripper_sequence.v1':
            steps = validate_gripper_steps(request.steps, world.state, list(request.constraints.allowed_parts))
        elif request.skill_id == 'gento.cartesian_sequence.v1':
            from .cartesian import prepare_offset
            steps, motion = prepare_offset(request.steps, world, backend, list(request.constraints.allowed_parts))
        else:
            steps = validate_steps(request.steps, backend.mapping, world.state['positions'], list(request.constraints.allowed_parts))
    except ControlError as exc:
        raise AgentError(exc.code, str(exc)) from exc
    return Plan('plan_' + uuid.uuid4().hex, session_id, request, world, time.monotonic(), tuple(steps), motion=motion)


def validate_start(plan, current, backend):
    try:
        require_feedback(current.state, movable=True)
        if plan.request.skill_id == 'gento.gripper_sequence.v1':
            for side in {step['side'] for step in plan.steps}:
                now = require_gripper(current.state, side)
                before = require_gripper(plan.world.state, side)
                if abs(now[0]-before[0]) > .05:
                    raise AgentError('stale_plan', 'Gripper moved after preparation')
    except ControlError as exc:
        raise AgentError(exc.code, str(exc)) from exc
    if current.state['boot_id'] != plan.world.state['boot_id']:
        raise AgentError('bridge_restarted', 'Bridge restarted after planning')
    if max(abs(v - current.state['positions'][n]) for n, v in plan.world.state['positions'].items()) > .01:
        raise AgentError('stale_plan', 'Robot moved after preparation')


def execute(plan, backend, cancel, emit):
    backend.execute(plan, cancel, emit)
