"""Geometry provenance and measurements; missing physical data stays explicit."""
import hashlib
import json
from pathlib import Path
import shlex
import subprocess
import time

import numpy as np

from gpt_g1.agent_contracts import AgentError

ROOT = Path(__file__).resolve().parents[1]


def geometry_status():
    calibration = json.loads((ROOT / 'config/calibration/index.json').read_text())
    mapping = json.loads((ROOT / 'config/joint_mapping.json').read_text())
    return {'visual_manipulation_ready': False,
            'model_source': mapping['source_urdf'], 'official_tool_frames': mapping['urdf_tool_fixed_joints'],
            'physical_tcp_verified': False, 'gripper_width_calibrated': False,
            'gripper_contact_calibrated': False, 'object_success_detector_ready': False,
            'cameras': {**{name: {'intrinsics_ready': row['intrinsics_ready'],
                                  'mount': row['camera_to_robot_extrinsics']}
                            for name, row in calibration['views'].items()},
                        **{row['serial']: {'mount': row['robot_mount'],
                                           'extrinsics': row['camera_to_robot_extrinsics']}
                           for row in calibration['local_realsense_devices']}},
            'planning_scope': 'Bounded model-tool offsets through move_arm; plan_arm_pose remains a read-only preview',
            'basic_control_camera_tcp_calibration_required': False,
            'bounded_tool_pose_api': 'move_arm',
            'missing': ['camera_to_robot_mounting_extrinsics', 'realsense_mount_assignment',
                        'physical_fingertip_tcp', 'gripper_width_and_contact_calibration',
                        'finger_and_environment_collision_geometry', 'object_tracking_and_success_evidence']}


def gripper_measurement(state, side, target_normalized=None):
    from .gripper import require_gripper
    from .control import ControlError
    if side not in ('left', 'right'):
        raise AgentError('invalid_request', 'side must be left or right')
    try:
        raw = require_gripper(state, side)
    except ControlError as exc:
        raise AgentError(exc.code, str(exc)) from exc
    target = None
    if target_normalized is not None:
        if isinstance(target_normalized, bool) or not isinstance(target_normalized, (int, float)) or not 0 <= target_normalized <= 1:
            raise AgentError('invalid_request', 'target_normalized must be within [0, 1]')
        target = 1.6 * (1 - target_normalized)
    return {'side': side, 'motor_position_rad': raw[0], 'motor_velocity_rad_s': raw[1],
            'motor_torque_nm': raw[2], 'target_motor_rad': target,
            'motor_error_rad': None if target is None else abs(raw[0] - target),
            'within_motor_tolerance': None if target is None else abs(raw[0] - target) <= .05,
            'low_speed_at_sample': abs(raw[1]) <= .03,
            'task_stop_confirmed': None, 'width_m': None, 'contact_verified': False,
            'physical_closed_verified': False, 'object_task_success_verified': False,
            'calibration_source': 'config/robot_snapshot/apex-tool/applied/dm_gripper.yaml',
            'reason': 'Official 0..1.6 rad is a motor command range; finger geometry and contact threshold are absent'}


def localize_pixel(metadata, pixel, *, capture_monotonic, now=None, deproject=None):
    """Measure a selected visible surface pixel, retaining its camera coordinate frame."""
    now = time.monotonic() if now is None else now
    if not 0 <= now - capture_monotonic + metadata['age_upper_bound_s_at_return'] <= 10:
        raise AgentError('stale_rgbd', 'Capture a new RGB-D observation')
    k = metadata['color_intrinsics']
    if (not isinstance(pixel, list) or len(pixel) != 2 or
            any(isinstance(x, bool) or not isinstance(x, int) for x in pixel) or
            not (0 <= pixel[0] < k['width'] and 0 <= pixel[1] < k['height'])):
        raise AgentError('invalid_pixel', 'Use integer [u, v] within the captured color image')
    if metadata.get('aligned_depth_intrinsics') != k or not 0 <= metadata.get('pair_delta_ms', 1e9) <= 40:
        raise AgentError('rgbd_profile', 'RGB and aligned depth must have matching profiles and timestamps')
    path = Path(metadata['depth_artifact'])
    expected = metadata.get('file_sha256', {}).get(path.name)
    if not expected or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise AgentError('artifact_changed', 'Depth artifact checksum does not match capture')
    depth = np.load(path, allow_pickle=False)
    if depth.shape != (k['height'], k['width']):
        raise AgentError('rgbd_profile', 'Depth shape differs from the captured profile')
    u, v = pixel
    z = float(depth[v, u])
    if not np.isfinite(z) or z <= 0:
        raise AgentError('missing_depth', 'Selected pixel has no valid depth; choose a visible surface')
    patch = depth[max(0, v - 2):v + 3, max(0, u - 2):u + 3]
    valid = patch[np.isfinite(patch) & (patch > 0)]
    spread = float(np.ptp(valid)) if len(valid) else 0.
    if len(valid) < min(5, patch.size) or spread > .05:
        raise AgentError('depth_discontinuity', 'Insufficient local depth or an object boundary; select a surface interior')
    result = (deproject or official_deproject)({'intrinsics': k, 'pixel': pixel, 'depth_m': z})
    result.update(coordinate_frame=metadata['serial'] + '_color_optical', pixel_uv=pixel,
                  source_color_timestamp_ms=metadata['color_timestamp_ms'],
                  source_depth_timestamp_ms=metadata['depth_timestamp_ms'],
                  depth_patch_range_m=spread, measurement_kind='visible_surface_point',
                  base_position_m=None, camera_to_robot_extrinsics_verified=False,
                  metric_accuracy_verified=False, suitable_for_robot_motion=False,
                  limitation='Aligned depth deprojection; mounting and physical metric accuracy are unverified')
    return result


def official_deproject(value):
    ssh = ['ssh', '-S', str(ROOT / '.runtime/ssh-control'), '-o', 'BatchMode=yes',
           '-o', 'ConnectTimeout=5', '-o', 'StrictHostKeyChecking=yes',
           '-o', 'UserKnownHostsFile=' + str(ROOT / 'config/ssh_known_hosts'), 'user@10.252.54.98']
    source = (ROOT / 'native/deproject_realsense.py').read_text()
    try:
        process = subprocess.run(ssh + [shlex.join(['python3', '-c', source])],
            input=json.dumps(value, allow_nan=False), text=True, capture_output=True, check=True, timeout=8)
        return json.loads(process.stdout)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise AgentError('deprojection_failed', 'Installed librealsense deprojection failed') from exc
