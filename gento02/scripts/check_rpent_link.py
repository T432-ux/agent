#!/usr/bin/env python3
"""Verify real RPent tools, artifacts and cleanup; opt in to a same-pose hold."""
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute-hold', action='store_true')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    run = ROOT / 'runs' / ('rpent_check_' + uuid.uuid4().hex)
    sink = NullDashboardEventSink()
    spec = get_robot_spec('gento')
    cli = argparse.ArgumentParser()
    cli.add_argument('--output-dir', default=str(run))
    spec.add_cli_args(cli, False)
    config_args = cli.parse_args(['--gento-backend', 'gento-control' if args.execute_hold else 'gento-readonly'])
    config = spec.parse_config(config_args)
    spec.prepare_memory(config_args, config)
    transport = GentoTransport()
    report = {'captured_at_utc': datetime.now(timezone.utc).isoformat(),
        'run_directory': str(run.relative_to(ROOT)), 'before': transport.snapshot(),
        'physical_hold_requested': args.execute_hold, 'live_llm_invoked': False,
        'object_task_success_verified': False}
    daemons, kwargs = spec.init_runtime(config_args, run, sink, None)
    client = kwargs['client']
    toolkit = None
    try:
        toolkit = get_toolkit('gento', runtime_kwargs=kwargs, dashboard_events=sink, config=config)
        for name, payload in [('observe_scene', {}), ('get_arm_pose', {'side': 'left'})]:
            result = toolkit.execute_tool(name, payload)
            assert not result.is_error, result.data
            report[name] = result.data
        if args.execute_hold:
            result = toolkit.execute_tool('move_arm_joints', {'side': 'left',
                'joint_positions_rad': report['get_arm_pose']['joint_positions_rad'], 'duration_s': 1.})
            report['hold'] = result.data
            assert not result.is_error, result.data
            assert result.data['joint_goal_verified'] is True
            report['episode'] = client.call('export_episode', {'execution_id': toolkit.last_task['execution_id']})
        finish = toolkit.execute_tool('finish', {'status': 'success',
            'summary': 'Measured same-pose joint hold verified' if args.execute_hold else 'Read actual joint feedback',
            'assessment': 'joint_executor' if args.execute_hold else 'agent_observation'})
        assert not finish.is_error, finish.data
        report['finish'] = finish.data
        report['artifact_manifest_exists'] = (run / 'states.json').is_file()
    finally:
        if toolkit:
            toolkit.close()
        for daemon in daemons:
            daemon.stop()
    report['owned_process_exit_code'] = client.process.poll()
    report['reader_thread_stopped'] = not client._reader.is_alive()
    report['after'] = transport.snapshot()
    assert report['owned_process_exit_code'] == 0
    assert report['reader_thread_stopped']
    assert report['after']['input_mode'] == 0
    assert report['after']['active_request'] is None
    report['ok'] = True
    path = args.output or run / 'rpent_link_check.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'ok': True, 'report': str(path), 'hold_executed': args.execute_hold,
        'input_mode': report['after']['input_mode'], 'process_cleanup_verified': True}))


if __name__ == '__main__':
    main()
