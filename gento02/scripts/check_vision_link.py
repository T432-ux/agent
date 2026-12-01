#!/usr/bin/env python3
"""Verify real RPent camera/RGB-D observations, artifacts and process cleanup."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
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
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    run = ROOT / 'runs' / ('vision_' + uuid.uuid4().hex)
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
              'live_llm_invoked': False, 'views': {}, 'rgbd': {}, 'run_directory': str(run)}
    daemons, kwargs = spec.init_runtime(setup, run, sink, None)
    toolkit = get_toolkit('gento', runtime_kwargs=kwargs, dashboard_events=sink, config=config)
    try:
        for camera in ['head_left', 'head_right', 'wrist_left', 'wrist_right']:
            result = toolkit.execute_tool('get_camera_frame', {'camera': camera})
            assert not result.is_error and len(result.images) == 1, result.data
            metadata = result.data
            assert metadata['age_s_at_return'] <= 2
            assert (metadata['width'], metadata['height']) == (1280, 720)
            shutil.copytree(Path(metadata['artifact']).parent, args.output / camera)
            metadata['evidence_directory'] = camera
            report['views'][camera] = metadata
        for serial in ['261922074849', '262622300609']:
            result = toolkit.execute_tool('get_rgbd_frame', {'serial': serial})
            assert not result.is_error and len(result.images) == 1, result.data
            metadata = result.data
            assert metadata['pipeline_stopped'] and metadata['finite_depth_fraction'] > 0
            assert metadata['age_upper_bound_s_at_return'] <= 8
            shutil.copytree(Path(metadata['metadata_artifact']).parent, args.output / serial)
            metadata['evidence_directory'] = serial
            report['rgbd'][serial] = metadata
        finish = toolkit.execute_tool('finish', {'status': 'success',
            'summary': 'Four GMSL images and both serial-addressed RGB-D sources recorded',
            'assessment': 'agent_observation'})
        assert not finish.is_error, finish.data
        report['finish'] = finish.data
        state = json.loads((run / 'states.json').read_text())
        assert len(state['run_artifacts']) >= 15
        for name in state['run_artifacts']:
            assert (run / name).is_file(), name
        report['rpent_artifacts'] = state
        report['ok'] = True
    finally:
        toolkit.close()
        for daemon in daemons:
            daemon.stop()
        client = kwargs['client']
        report['owned_process_exit_code'] = client.process.poll()
        report['reader_thread_stopped'] = not client._reader.is_alive()
        report['after'] = monitor.snapshot()
        report['no_actuator_commands_sent'] = all(
            report['before']['transport_diagnostics'][key] == report['after']['transport_diagnostics'][key]
            for key in ['samples_sent', 'gripper_samples_sent', 'input_requests'])
        (args.output / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n')
    assert report['owned_process_exit_code'] == 0 and report['reader_thread_stopped']
    assert report['no_actuator_commands_sent']
    print(json.dumps({'ok': True, 'report': str(args.output / 'report.json')}))


if __name__ == '__main__':
    main()
