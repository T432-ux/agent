"""Offline subprocess entry exercising the real Gento agent CLI branch."""
from unittest.mock import patch
from pathlib import Path

from test_control_chain import BridgeCore, FakeIO, FakeTransport, MAPPING


def serve():
    from gpt_g1.__main__ import main
    core = BridgeCore(FakeIO(), MAPPING)
    core.io.state['input_mode'] = 0

    class Transport(FakeTransport):
        def __init__(self, *, commands_enabled=False):
            super().__init__(core)
            self.can_command = commands_enabled

        def close(self):
            core.close()

    class Camera:
        def save_frame(self, camera, directory):
            path = Path(__file__).resolve().parents[1] / 'observations/extension_20261112/cameras_initial' / (camera+'.jpg')
            return {'camera': camera, 'view_artifact': str(path), 'artifact': str(path),
                    'source_timestamp_ns': 123456789, 'validation_scope': 'offline_camera_fixture'}

    def save_rgbd(backend, camera, directory, *, include_preview=True):
        from gpt_g1.agent_contracts import AgentError
        if not backend.cameras_enabled:
            raise AgentError('cameras_disabled', 'Cameras disabled in this session')
        path = Path(__file__).resolve().parents[1] / 'observations/extension_20261112' / ('realsense_' + camera)
        return {'serial': camera, 'color_artifact': str(path / 'color.jpg'),
                'depth_artifact': str(path / 'depth_aligned_m.npy'),
                'metadata_artifact': str(path / 'metadata.json'),
                'camera_to_robot_extrinsics_verified': False,
                'validation_scope': 'offline_rgbd_fixture'}

    def solve_hold(backend, world, side, position_m, quaternion_xyzw, *, max_joint_delta_rad):
        # This fixture supports a current-pose hold only. The production compiler
        # independently recomputes FK, so any other requested pose is rejected.
        names = MAPPING['groups'][side + '_arm']
        return dict(ik_converged=True, joint_names=names,
            joint_positions_rad=[world.state['positions'][n] for n in names],
            collision={'sampled_path_clear': True, 'scope': 'offline_fixture'})

    try:
        with patch('gento_agent.transport.GentoTransport', Transport), patch('gento_agent.camera.CameraClient', Camera), patch('gento_agent.backend.GentoBackend.save_rgbd_frame', save_rgbd), patch('gento_agent.backend.GentoBackend.solve_tool_pose', solve_hold):
            raise SystemExit(main())
    finally:
        core.close()
