from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import threading
import time
import uuid

from gpt_g1.agent_contracts import AgentError
from .control import ControlError, require_feedback

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Observation:
    observation_id: str
    captured_monotonic_s: float
    captured_at: str
    state: dict

    def to_dict(self):
        return dict(observation_id=self.observation_id, captured_at=self.captured_at,
                    state=self.state, robot_model='Gento_luna_v3_680',
                    coordinate_frame='base_link', angle_unit='radian',
                    entities=[], visual_manipulation_ready=False)

    def require_fresh(self, now):
        if not 0 <= now - self.captured_monotonic_s <= 2:
            raise AgentError('stale_observation', 'Observe again before preparing or starting')
        try:
            require_feedback(self.state)
        except ControlError as exc:
            raise AgentError(exc.code, str(exc)) from exc


class GentoBackend:
    def __init__(self, transport, *, cameras=True):
        self.transport = transport
        self.can_command = transport.can_command
        self.execution_scope = 'hardware_control' if self.can_command else 'hardware_observation_only'
        self.mapping = json.loads((ROOT / 'config/joint_mapping.json').read_text())
        self.owner = None
        self.active = None
        self.last = None
        self.cameras_enabled = cameras
        self.camera_client = None
        self.rgbd_captures = {}

    @property
    def virtual_time_s(self):
        return time.monotonic()

    def bind_owner(self):
        if self.owner is not None:
            raise AgentError('owner_conflict', 'Gento backend already has a command owner')
        self.owner = threading.get_ident()

    def observe(self):
        before = time.monotonic()
        value = self.transport.snapshot()
        # Conservatively include the entire round-trip in the reported ages.
        rtt = time.monotonic() - before
        for key in ('joint_age_s', 'state_age_s'):
            value[key] = value.get(key, 1e9) + rtt
        self.last = value
        return Observation('obs_' + uuid.uuid4().hex, time.monotonic(),
                           datetime.now(timezone.utc).isoformat(), value)

    def feedback_diagnostics(self):
        return self.last

    def save_camera_frame(self, camera, directory):
        if not self.cameras_enabled:
            raise AgentError('cameras_disabled', 'This session started with cameras disabled')
        if self.camera_client is None:
            from .camera import CameraClient
            self.camera_client = CameraClient()
        return self.camera_client.save_frame(camera, directory)

    def save_rgbd_frame(self, camera, directory, *, include_preview=True):
        if not self.cameras_enabled:
            raise AgentError('cameras_disabled', 'This session started with cameras disabled')
        known = json.loads((ROOT / 'config/calibration/index.json').read_text())['local_realsense_devices']
        if camera not in {row['serial'] for row in known}:
            raise AgentError('invalid_camera', 'Select a RealSense device by its enumerated serial')
        if self.transport.snapshot()['active_request'] is not None:
            raise AgentError('busy', 'Wait for the active motion task before finite RGB-D capture')
        import subprocess
        import sys
        import uuid
        output = Path(directory) / (camera + '_' + uuid.uuid4().hex)
        try:
            captured = subprocess.run([sys.executable, '-B', str(ROOT / 'scripts/capture_realsense.py'),
                '--serial', camera, '--output', str(output)], capture_output=True, text=True, timeout=60, check=True)
            result = json.loads(captured.stdout)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            detail = getattr(exc, 'stderr', '') or str(exc)
            raise AgentError('rgbd_capture_failed', 'Official local RGB-D capture failed: ' + detail[-1600:]) from exc
        if not include_preview:
            result.pop('depth_preview_artifact', None)
        capture_id = 'rgbd_' + uuid.uuid4().hex
        result['capture_id'] = capture_id
        self.rgbd_captures = {capture_id: (result, time.monotonic())}
        return result

    def geometry_status(self):
        from .manipulation import geometry_status
        return geometry_status()

    def localize_rgbd_pixel(self, capture_id, pixel_uv):
        from .manipulation import localize_pixel
        if capture_id not in self.rgbd_captures:
            raise AgentError('unknown_capture', 'Use the latest RGB-D capture_id from this session')
        metadata, began = self.rgbd_captures[capture_id]
        return localize_pixel(metadata, pixel_uv, capture_monotonic=began)

    def assess_gripper_state(self, side, target_normalized=None):
        from .manipulation import gripper_measurement
        world = self.observe()
        world.require_fresh(time.monotonic())
        result = gripper_measurement(world.state, side, target_normalized)
        result['observation_id'] = world.observation_id
        return result

    def plan_arm_pose(self, side, position_m, quaternion_xyzw):
        world = self.observe()
        world.require_fresh(time.monotonic())
        result = self.solve_tool_pose(world, side, position_m, quaternion_xyzw)
        result.update(observation_id=world.observation_id, plan_id=None, hardware_execution_ready=False)
        return result

    def solve_tool_pose(self, world, side, position_m, quaternion_xyzw, *, max_joint_delta_rad=.15):
        if side not in ('left', 'right'):
            raise AgentError('invalid_request', 'side must be left or right')
        if world.state['active_request'] is not None:
            raise AgentError('busy', 'Wait for the current task before computing a pose preview')
        result = self.transport.request('/preview_geometry', {
            'boot_id': world.state['boot_id'], 'positions': world.state['positions'], 'side': side,
            'position_m': position_m, 'quaternion_xyzw': quaternion_xyzw,
            'max_joint_delta_rad': max_joint_delta_rad}, timeout=18)
        # Check the independent local FK against the remote official model.
        from .kinematics import forward
        import numpy as np
        from scipy.spatial.transform import Rotation
        local = forward(ROOT / self.mapping['source_urdf'], world.state['positions'], side + '_tool')
        remote = result['seed_tool_pose']
        error = np.linalg.norm(np.asarray(local['position_m']) - remote['position_m'])
        rot = (Rotation.from_quat(local['quaternion_xyzw']).inv() * Rotation.from_quat(remote['quaternion_xyzw'])).magnitude()
        if error > 1e-5 or rot > 1e-5:
            raise AgentError('model_mismatch', 'Remote official model differs from the local imported URDF')
        result['model_fk_agreement_verified'] = True
        return result

    def execute(self, plan, cancel, emit):
        if threading.get_ident() != self.owner:
            raise AgentError('owner_conflict', 'Only runtime worker may command Gento')
        self.active = 'motion_' + uuid.uuid4().hex
        # Set before dispatch: an ambiguous network result still triggers stop.
        result = self.transport.execute(self.active, list(plan.steps),
            list(plan.request.constraints.allowed_parts), plan.world.state['positions'])
        emit('command_sent', {'request_id': self.active, 'accepted': result['status']})
        gripper = plan.request.skill_id == 'gento.gripper_sequence.v1'
        stage = 'gripper_sequence' if gripper else ('tool_pose_sequence' if plan.motion else 'joint_sequence')
        emit('stage_started', {'stage': stage})
        deadline = time.monotonic() + sum(s['duration_s'] + 3 for s in plan.steps) + 5
        while True:
            if cancel.is_set():
                raise AgentError('cancelled', 'Cancellation requested')
            result = self.transport.task(self.active)
            if result['status'] == 'completed':
                if result.get('task_verified') is not True or result.get('stop', {}).get('stop_confirmed') is not True:
                    raise AgentError('unverified_result', 'Bridge has no measured completion/stop evidence')
                pose_evidence = None
                if plan.motion:
                    from .cartesian import verify_tool_goal
                    current = self.observe()
                    current.require_fresh(time.monotonic())
                    pose_evidence = verify_tool_goal(self.mapping, current.state['positions'], plan.motion)
                    emit('tool_pose_measured', pose_evidence)
                emit('stage_completed', {'stage': stage, 'evidence': result})
                emit('task_verified', {'object_task_success': False, 'joint_goal_verified': not gripper,
                    'tool_pose_goal_verified': pose_evidence is not None,
                    'gripper_response_verified': gripper and bool(result['goal_evidence']) and
                        all(e.get('feedback_settled') is True for e in result['goal_evidence']),
                    'gripper_goal_verified': gripper and bool(result['goal_evidence']) and
                        all(e.get('target_position_verified') is True for e in result['goal_evidence'])})
                self.active = None
                return
            if result['status'] in ('failed', 'cancelled'):
                error = result.get('error') or {'code': 'bridge_failed', 'message': result['status']}
                raise AgentError(error['code'], error['message'])
            if time.monotonic() >= deadline:
                raise AgentError('action_timeout', 'Gento finite motion exceeded its deadline')
            cancel.wait(.1)

    def stop(self, reason):
        if self.active is None:
            return {'stop_confirmed': None, 'reason': 'No active bridge task'}
        result = self.transport.stop(self.active)
        deadline = time.monotonic() + 2.5
        while result['status'] not in ('completed', 'failed', 'cancelled') and time.monotonic() < deadline:
            time.sleep(.05)
            result = self.transport.task(self.active)
        self.active = None
        return result.get('stop', {'stop_confirmed': False, 'reason': reason})

    def arm_pose(self, side):
        if side not in ('left', 'right'):
            raise AgentError('invalid_request', 'side must be left or right')
        from .kinematics import forward
        world = self.observe()
        world.require_fresh(time.monotonic())
        names = self.mapping['groups'][side + '_arm']
        return dict(forward(ROOT / self.mapping['source_urdf'], world.state['positions'], side + '_tool'),
                    joint_names=names, joint_positions_rad=[world.state['positions'][n] for n in names],
                    observation_id=world.observation_id)
