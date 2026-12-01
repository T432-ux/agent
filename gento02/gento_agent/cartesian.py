"""Bound a base-frame tool offset to the existing finite joint executor."""
import numpy as np
from scipy.spatial.transform import Rotation

from gpt_g1.agent_contracts import AgentError, fields
from .backend import ROOT
from .control import numeric, validate_steps, MAX_STEP
from .kinematics import forward


def vector(value, name, limit):
    if not isinstance(value, list) or len(value) != 3:
        raise AgentError('invalid_request', name + ' must contain three numbers')
    result = np.array([numeric(x, -limit, limit, name) for x in value])
    if np.linalg.norm(result) > limit + 1e-12:
        raise AgentError('pose_step_limit', name + ' exceeds its norm limit')
    return result


def prepare_offset(steps, world, backend, allowed_parts):
    if not isinstance(steps, list) or len(steps) != 1:
        raise AgentError('invalid_request', 'One current-pose offset per action is supported')
    step = steps[0]
    fields(step, {'side', 'delta_xyz_m', 'duration_s'}, {'delta_rpy_rad'})
    side = step['side']
    if side not in ('left', 'right') or allowed_parts != [side + '_arm']:
        raise AgentError('unsupported_scope', 'Select only the arm named by the offset')
    delta = vector(step['delta_xyz_m'], 'delta_xyz_m', .03)
    rpy = vector(step.get('delta_rpy_rad', [0., 0., 0.]), 'delta_rpy_rad', .15)
    duration = numeric(step['duration_s'], .5, 15, 'duration_s')
    current = forward(ROOT / backend.mapping['source_urdf'], world.state['positions'], side + '_tool')
    target_xyz = (np.array(current['position_m']) + delta).tolist()
    target_quat = (Rotation.from_euler('xyz', rpy) * Rotation.from_quat(current['quaternion_xyzw'])).as_quat().tolist()
    solved = backend.solve_tool_pose(world, side, target_xyz, target_quat, max_joint_delta_rad=MAX_STEP)
    if not solved.get('ik_converged'):
        raise AgentError('ik_not_converged', 'Tool-pose solver did not converge within the bounded joint range')
    if solved.get('joint_names') != backend.mapping['groups'][side + '_arm']:
        raise AgentError('model_mismatch', 'IK joint ordering differs from the configured arm')
    if solved.get('collision', {}).get('sampled_path_clear') is not True:
        raise AgentError('model_collision', 'The official model reports collision on this joint path')
    joints = validate_steps([{'side': side, 'positions_rad': solved['joint_positions_rad'],
                              'duration_s': duration}], backend.mapping, world.state['positions'], allowed_parts)
    # Recompute the returned endpoint locally; remote flags alone cannot certify it.
    expected = dict(world.state['positions'])
    expected.update(zip(solved['joint_names'], joints[0]['positions_rad']))
    goal = {'side': side, 'coordinate_frame': 'base_link', 'link': side + '_tool',
            'position_m': target_xyz, 'quaternion_xyzw': target_quat,
            'position_tolerance_m': .003, 'orientation_tolerance_rad': .01,
            'delta_xyz_m': delta.tolist(), 'delta_rpy_rad': rpy.tolist(),
            'trajectory': 'joint_interpolation', 'physical_tcp_verified': False,
            'collision': solved['collision']}
    verify_tool_goal(backend.mapping, expected, goal, position_tolerance=.0005, orientation_tolerance=.003)
    return joints, goal


def verify_tool_goal(mapping, positions, goal, *, position_tolerance=None, orientation_tolerance=None):
    actual = forward(ROOT / mapping['source_urdf'], positions, goal['link'])
    translation = float(np.linalg.norm(np.array(actual['position_m']) - goal['position_m']))
    rotation = float((Rotation.from_quat(actual['quaternion_xyzw']).inv() *
                      Rotation.from_quat(goal['quaternion_xyzw'])).magnitude())
    if translation > (position_tolerance or goal['position_tolerance_m']) or rotation > (orientation_tolerance or goal['orientation_tolerance_rad']):
        raise AgentError('tool_pose_goal_error', 'Measured model tool frame is outside the requested pose tolerance')
    return {'link': goal['link'], 'coordinate_frame': 'base_link', 'pose': actual,
            'position_error_m': translation, 'orientation_error_rad': rotation,
            'model_tool_pose_verified': True, 'physical_tcp_verified': False}
