#!/usr/bin/env python3
"""Finite model-tool offset and return through actual RPent tools."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import uuid

import numpy as np
from scipy.spatial.transform import Rotation

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT.parent/'integrations/RPent'), str(ROOT), str(ROOT.parent/'src')]
os.environ.setdefault('GENTO_BRIDGE_TOKEN_FILE', str(ROOT/'.runtime/bridge-token'))
from rpent.robots.base import get_robot_spec, get_toolkit
from rpent.dashboard.events import NullDashboardEventSink
from gento_agent.kinematics import forward


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--side', choices=['left', 'right'], required=True)
    parser.add_argument('--delta-z-m', type=float, default=.003)
    parser.add_argument('--mode', choices=['up', 'wrist'], default='up')
    parser.add_argument('--return-mode', choices=['measured-goal', 'inverse-offset'], default='measured-goal')
    parser.add_argument('--execute', action='store_true')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if not args.execute or not .001 <= args.delta_z_m <= .005:
        parser.error('--execute and a 1–5 mm upward offset are required')
    args.output.mkdir(parents=True, exist_ok=False)
    run = ROOT/'runs'/('tool_pose_'+uuid.uuid4().hex)
    spec = get_robot_spec('gento'); cli = argparse.ArgumentParser()
    cli.add_argument('--output-dir', default=str(run)); spec.add_cli_args(cli, False)
    setup = cli.parse_args(['--gento-backend', 'gento-control']); config = spec.parse_config(setup)
    spec.prepare_memory(setup, config); sink = NullDashboardEventSink()
    daemons, kwargs = spec.init_runtime(setup, run, sink, None)
    toolkit = get_toolkit('gento', runtime_kwargs=kwargs, dashboard_events=sink, config=config)
    report = {'at_utc': datetime.now(timezone.utc).isoformat(), 'side': args.side,
              'live_llm_invoked': False, 'run_directory': str(run),
              'return_mode': args.return_mode, 'stages': []}

    def call(name, payload):
        result = toolkit.execute_tool(name, payload)
        if result.is_error:
            raise RuntimeError(json.dumps(result.data))
        return result.data

    try:
        report['before'] = call('observe_scene', {})
        original = call('get_arm_pose', {'side': args.side})
        report['original_pose'] = original
        for stage in ['offset', 'return']:
            if stage == 'offset':
                delta, rpy = [0., 0., args.delta_z_m], [0., 0., 0.]
                if args.mode == 'wrist':
                    mapping = json.loads((ROOT/'config/joint_mapping.json').read_text())
                    positions = dict(report['before']['state']['positions'])
                    positions[mapping['groups'][args.side+'_arm'][-1]] += .01
                    candidate = forward(ROOT/mapping['source_urdf'], positions, args.side+'_tool')
                    delta = (np.array(candidate['position_m'])-original['position_m']).tolist()
                    rpy = (Rotation.from_quat(candidate['quaternion_xyzw']) *
                           Rotation.from_quat(original['quaternion_xyzw']).inv()).as_euler('xyz').tolist()
            else:
                current = call('get_arm_pose', {'side': args.side})
                delta = (np.array(original['position_m']) - current['position_m']).tolist()
                rpy = (Rotation.from_quat(original['quaternion_xyzw']) *
                       Rotation.from_quat(current['quaternion_xyzw']).inv()).as_euler('xyz').tolist()
                if args.return_mode == 'inverse-offset':
                    first = report['stages'][0]
                    delta = (-np.array(first['delta_xyz_m'])).tolist()
                    rpy = Rotation.from_euler('xyz', first['delta_rpy_rad']).inv().as_euler('xyz').tolist()
                if np.linalg.norm(delta) > .01 or np.linalg.norm(rpy) > .03:
                    raise RuntimeError('Return offset exceeds this trial scope')
            row = {'stage': stage, 'delta_xyz_m': delta, 'delta_rpy_rad': rpy}
            report['stages'].append(row)
            result = toolkit.execute_tool('move_arm', dict(side=args.side,
                delta_xyz_m=delta, delta_rpy_rad=rpy, duration_s=3.))
            row['result'] = result.data
            if toolkit.last_task:
                row['episode'] = kwargs['client'].call('export_episode', {'execution_id': toolkit.last_task['execution_id']})
            if result.is_error:
                raise RuntimeError(json.dumps(result.data))
            assert result.data['tool_pose_goal_verified'] and result.data['stop']['stop_confirmed']
            row['measured_pose'] = call('get_arm_pose', {'side': args.side})
            row['state'] = call('observe_scene', {})
            frame = toolkit.execute_tool('get_camera_frame', {'camera': 'wrist_'+args.side})
            assert not frame.is_error, frame.data
            (args.output/(stage+'.jpg')).write_bytes(frame.images[0])
            row['image'] = frame.data
        report['after'] = call('observe_scene', {})
        actual = report['stages'][0]['measured_pose']['position_m']
        report['mode'] = args.mode
        report['measured_displacement_m'] = (np.array(actual)-original['position_m']).tolist()
        report['measured_rotation_rad'] = float((Rotation.from_quat(report['stages'][0]['measured_pose']['quaternion_xyzw']) * Rotation.from_quat(original['quaternion_xyzw']).inv()).magnitude())
        report['return_position_error_m'] = float(np.linalg.norm(np.array(report['stages'][1]['measured_pose']['position_m'])-original['position_m']))
        report['return_orientation_error_rad'] = float((Rotation.from_quat(report['stages'][1]['measured_pose']['quaternion_xyzw']) * Rotation.from_quat(original['quaternion_xyzw']).inv()).magnitude())
        assert report['return_position_error_m'] <= .003 and report['return_orientation_error_rad'] <= .01, 'Measured return outside model tool tolerance'
        report['finish'] = call('finish', {'status': 'success', 'summary': 'Measured model tool offset and return', 'assessment': 'joint_executor'})
        report['ok'] = True
    except BaseException as exc:
        report['error'] = str(exc)
        raise
    finally:
        toolkit.close()
        for daemon in daemons:
            daemon.stop()
        report['owned_process_exit_code'] = kwargs['client'].process.poll()
        (args.output/'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n')
        print(json.dumps({'ok': report.get('ok', False), 'report': str(args.output/'report.json'),
                          'displacement_m': report.get('measured_displacement_m'),
                          'return_error_m': report.get('return_position_error_m')}))


if __name__ == '__main__':
    main()
