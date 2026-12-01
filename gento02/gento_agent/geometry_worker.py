"""Offline model computations in the official ROS container; no ROS/SDK connection."""
import json
from pathlib import Path
import sys

import numpy as np
import pinocchio as pin
import coal

PACKAGE = Path('/opt/kernelmind/apex/install/marvin_description/share/marvin_description')
URDF = PACKAGE / 'urdf/Gento_Luna_v3_680/Gento_Luna_v3_680.urdf'


def compute(request):
    required = {'side', 'positions', 'position_m', 'quaternion_xyzw'}
    if not required <= set(request) or set(request) - required - {'max_joint_delta_rad'}:
        raise ValueError('Unexpected geometry request fields')
    joint_delta = request.get('max_joint_delta_rad', .15)
    if type(joint_delta) not in (int, float) or not 0 < joint_delta <= .15:
        raise ValueError('Joint search range must be in (0, 0.15] rad')
    side = request['side']
    if side not in ('left', 'right'):
        raise ValueError('Invalid arm side')
    xyz = np.asarray(request['position_m'], dtype=float)
    quat = np.asarray(request['quaternion_xyzw'], dtype=float)
    if xyz.shape != (3,) or quat.shape != (4,) or not np.isfinite(np.r_[xyz, quat]).all():
        raise ValueError('A finite xyz and xyzw quaternion are required')
    if abs(np.linalg.norm(quat) - 1) > 1e-3:
        raise ValueError('Quaternion must have unit norm')
    model, geometry = pin.buildModelsFromUrdf(str(URDF), package_dirs=[str(PACKAGE.parent)],
                                             geometry_types=[pin.GeometryType.COLLISION])
    data = model.createData()
    names = list(model.names)[1:]
    if set(request['positions']) != set(names) or model.nq != 22 or model.nv != 22:
        raise ValueError('Expected all 22 named joints from the Luna v3 680 model')
    q = np.zeros(model.nq)
    for i, name in enumerate(model.names):
        if i:
            q[model.joints[i].idx_q] = request['positions'][name]
    if not np.isfinite(q).all() or (q < model.lowerPositionLimit).any() or (q > model.upperPositionLimit).any():
        raise ValueError('Seed violates official joint limits')
    seed = q.copy()
    arm_names = ['Arm_' + ('L' if side == 'left' else 'R') + str(i) + '_Joint' for i in range(1, 8)]
    indices = [model.joints[model.getJointId(n)].idx_q for n in arm_names]
    fid = model.getFrameId(side + '_tool')
    target = pin.SE3(pin.Quaternion(quat / np.linalg.norm(quat)).matrix(), xyz)
    pin.framesForwardKinematics(model, data, q)
    start_pose = data.oMf[fid].copy()
    if np.linalg.norm(start_pose.translation - xyz) > .03:
        raise ValueError('Preview translation exceeds 3 cm from the seed')
    if np.linalg.norm(pin.log3(start_pose.rotation.T @ target.rotation)) > .15:
        raise ValueError('Preview orientation exceeds 0.15 rad from the seed')
    lower = np.maximum(model.lowerPositionLimit[indices], seed[indices] - joint_delta)
    upper = np.minimum(model.upperPositionLimit[indices], seed[indices] + joint_delta)
    # Damped local IK using the installed Pinocchio Jacobian and official limits.
    # Every unselected joint remains bit-for-bit equal to the captured seed.
    for iteration in range(300):
        pin.framesForwardKinematics(model, data, q)
        pose = data.oMf[fid]
        error = pin.log6(pose.actInv(target)).vector
        if np.linalg.norm(error[:3]) <= .0005 and np.linalg.norm(error[3:]) <= .003:
            break
        jac = pin.computeFrameJacobian(model, data, q, fid, pin.ReferenceFrame.LOCAL)[:, indices]
        update = jac.T @ np.linalg.solve(jac @ jac.T + np.eye(6) * 1e-5, error)
        update *= min(1., .02 / max(1e-12, float(np.max(np.abs(update)))))
        next_arm = np.clip(q[indices] + update, lower, upper)
        if np.max(np.abs(next_arm - q[indices])) < 1e-10:
            break
        q[indices] = next_arm
    pin.framesForwardKinematics(model, data, q)
    pose = data.oMf[fid].copy()
    pos_error = float(np.linalg.norm(pose.translation - xyz))
    rot_error = float(np.linalg.norm(pin.log3(pose.rotation.T @ target.rotation)))
    converged = pos_error <= .0005 and rot_error <= .003

    # Fixed assemblies and directly connected joint bodies have intentional mesh
    # overlap. Exclusions are structural, not a manufacturer-approved SRDF.
    skipped = 0
    for a in range(len(geometry.geometryObjects)):
        pa = geometry.geometryObjects[a].parentJoint
        for b in range(a + 1, len(geometry.geometryObjects)):
            pb = geometry.geometryObjects[b].parentJoint
            if pa == pb or model.parents[pa] == pb or model.parents[pb] == pa:
                skipped += 1
                continue
            geometry.addCollisionPair(pin.CollisionPair(a, b))
    gd = pin.GeometryData(geometry)
    steps = max(1, int(np.ceil(np.max(np.abs(q - seed)) / .005)))
    collisions = []
    seen = set()
    for sample, fraction in enumerate(np.linspace(0, 1, steps + 1)):
        point = seed + fraction * (q - seed)
        pin.computeCollisions(model, data, geometry, gd, point, False)
        for i, result in enumerate(gd.collisionResults):
            if result.isCollision() and i not in seen:
                pair = geometry.collisionPairs[i]
                collisions.append({'geometry_a': geometry.geometryObjects[pair.first].name,
                                   'geometry_b': geometry.geometryObjects[pair.second].name,
                                   'first_path_fraction': float(fraction)})
                seen.add(i)
    def describe(transform):
        return {'position_m': transform.translation.tolist(),
                'quaternion_xyzw': pin.Quaternion(transform.rotation).coeffs().tolist()}
    return {'solver': 'installed Pinocchio damped local IK', 'pinocchio_version': pin.__version__,
            'coal_version': coal.__version__, 'model_source': str(URDF),
            'coordinate_frame': 'base_link', 'tool_frame': side + '_tool',
            'seed_tool_pose': describe(start_pose), 'result_tool_pose': describe(pose),
            'ik_converged': converged, 'iterations': iteration + 1,
            'position_error_m': pos_error, 'orientation_error_rad': rot_error,
            'joint_names': arm_names, 'joint_positions_rad': q[indices].tolist(),
            'other_joints_held': True,
            'collision': {'engine': 'installed Coal on official URDF collision meshes',
                'checked_pairs': len(geometry.collisionPairs), 'excluded_structural_pairs': skipped,
                'path_samples': steps + 1, 'max_joint_sample_spacing_rad': .005,
                'collisions': collisions, 'sampled_path_clear': not collisions,
                'continuous_collision_checked': False, 'environment_checked': False,
                'finger_geometry_present': False, 'exclusions_physically_validated': False},
            'candidate_available': converged and not collisions,
            'hardware_execution_ready': False, 'motion_commands_sent': 0,
            'missing': ['physical_fingertip_tcp', 'finger_collision_geometry',
                        'calibrated_environment_geometry', 'validated_collision_exclusions']}


if __name__ == '__main__':
    try:
        print(json.dumps(compute(json.load(sys.stdin)), allow_nan=False))
    except Exception as exc:
        print(json.dumps({'error': str(exc)}))
        sys.exit(1)
