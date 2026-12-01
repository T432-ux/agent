#!/usr/bin/env python3
"""Exercise RPent's geometry/measurement tools on the robot without motion."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT.parent / 'integrations/RPent'), str(ROOT), str(ROOT.parent / 'src')]
os.environ.setdefault('GENTO_BRIDGE_TOKEN_FILE', str(ROOT / '.runtime/bridge-token'))
from rpent.dashboard.events import NullDashboardEventSink
from rpent.robots.base import get_robot_spec, get_toolkit
from gento_agent.transport import GentoTransport
from gento_agent.kinematics import forward
from gento_agent.manipulation import official_deproject
import numpy as np


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    run = ROOT / 'runs' / ('geometry_' + uuid.uuid4().hex)
    spec = get_robot_spec('gento')
    cli = argparse.ArgumentParser()
    cli.add_argument('--output-dir', default=str(run))
    spec.add_cli_args(cli, False)
    setup = cli.parse_args(['--gento-backend', 'gento-readonly'])
    config = spec.parse_config(setup)
    spec.prepare_memory(setup, config)
    sink = NullDashboardEventSink()
    monitor = GentoTransport()
    report = {'captured_at_utc': datetime.now(timezone.utc).isoformat(), 'before': monitor.snapshot(),
              'live_llm_invoked': False, 'run_directory': str(run), 'tools': {}, 'rgbd': {}}
    daemons, kwargs = spec.init_runtime(setup, run, sink, None)
    toolkit = get_toolkit('gento', runtime_kwargs=kwargs, dashboard_events=sink, config=config)
    try:
        def call(name, arguments):
            result = toolkit.execute_tool(name, arguments)
            assert not result.is_error, (name, result.data)
            return result.data
        report['tools']['geometry_status'] = call('geometry_status', {})
        for side in ('left', 'right'):
            observed = call('observe_scene', {})
            positions = dict(observed['state']['positions'])
            positions['Arm_' + ('L' if side == 'left' else 'R') + '7_Joint'] += .02
            pose = forward(ROOT / 'assets/marvin_description/urdf/Gento_Luna_v3_680/Gento_Luna_v3_680.urdf',
                           positions, side + '_tool')
            plan = call('plan_arm_pose', {'side': side, 'position_m': pose['position_m'],
                                         'quaternion_xyzw': pose['quaternion_xyzw']})
            assert plan['ik_converged'] and plan['other_joints_held'] and plan['model_fk_agreement_verified'], plan
            assert plan['collision']['checked_pairs'] > 0
            assert plan['hardware_execution_ready'] is False and plan['plan_id'] is None
            report['tools'][side + '_pose_preview'] = plan
        report['tools']['left_gripper'] = call('assess_gripper_state',
            {'side': 'left', 'target_normalized': 0.2713651835918427})
        bad = toolkit.execute_tool('plan_arm_pose', {'side': 'left', 'position_m': [20., 0., 0.],
                                                   'quaternion_xyzw': [0., 0., 0., 1.]})
        assert bad.is_error
        report['invalid_pose_rejected'] = bad.data
        for serial in ('261922074849', '262622300609'):
            metadata = call('get_rgbd_frame', {'serial': serial})
            depth = np.load(metadata['depth_artifact'], allow_pickle=False)
            pixel = None
            # Select a smooth visible surface to validate projection, not an object.
            h, w = depth.shape
            for v in range(h // 2, h - 3, 5):
                for u in range(w // 2, w - 3, 5):
                    patch = depth[v-2:v+3, u-2:u+3]
                    if np.isfinite(patch).all() and np.min(patch) > 0 and np.ptp(patch) < .04:
                        pixel = [u, v]
                        break
                if pixel:
                    break
            assert pixel is not None, 'No suitable depth patch for the projection check'
            point = call('localize_rgbd_pixel', {'capture_id': metadata['capture_id'], 'pixel_uv': pixel})
            assert point['position_m'][2] > 0 and point['base_position_m'] is None
            assert not point['suitable_for_robot_motion']
            k = metadata['color_intrinsics']
            center = official_deproject({'intrinsics': k, 'pixel': [k['cx'], k['cy']], 'depth_m': 1.})
            np.testing.assert_allclose(center['position_m'], [0, 0, 1], atol=1e-6)
            report['rgbd'][serial] = {'metadata': metadata, 'point': point, 'principal_point_check': center}
        report['finish'] = call('finish', {'status': 'success', 'summary': 'Read-only geometry and measurement tools verified',
                                          'assessment': 'agent_observation'})
        report['ok'] = True
    finally:
        toolkit.close()
        for daemon in daemons:
            daemon.stop()
        client = kwargs['client']
        report['owned_process_exit_code'] = client.process.poll()
        report['reader_thread_stopped'] = not client._reader.is_alive()
        report['after'] = monitor.snapshot()
        report['no_actuator_commands_sent'] = all(report['before']['transport_diagnostics'][key] ==
            report['after']['transport_diagnostics'][key] for key in ['samples_sent', 'gripper_samples_sent', 'input_requests'])
        (args.output / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    assert report['owned_process_exit_code'] == 0 and report['reader_thread_stopped']
    assert report['no_actuator_commands_sent']
    print(json.dumps({'ok': True, 'report': str(args.output / 'report.json')}))


if __name__ == '__main__':
    main()
