#!/usr/bin/env python3
"""Verify the real shared agent/SSH/ROS path without issuing joint commands.

If the robot reports a fault, additionally verify that both executor layers reject
a same-pose task. When healthy this script performs observations only.
"""
from datetime import datetime, timezone
import argparse
import json
import os
from pathlib import Path
import sys
import urllib.request
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT.parent / 'src')]
os.environ.setdefault('GENTO_BRIDGE_TOKEN_FILE', str(ROOT / '.runtime/bridge-token'))

from gpt_g1.agent_client import ServiceClient
from gpt_g1.agent_contracts import AgentError
from gento_agent.transport import GentoTransport
from gento_agent.control import ControlError, require_feedback


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    run = ROOT / 'runs' / ('control_link_' + uuid.uuid4().hex)
    mapping = json.loads((ROOT / 'config/joint_mapping.json').read_text())
    transport = GentoTransport(commands_enabled=True)
    before = transport.snapshot()
    report = {'captured_at_utc': datetime.now(timezone.utc).isoformat(), 'before': before,
              'physical_motion_tested': False, 'run_directory': str(run.relative_to(ROOT))}
    with ServiceClient(ROOT.parent, run, backend='gento-control', cameras=False) as client:
        report['ready'] = client.ready
        report['skills'] = client.call('list_skills', {})
        world = client.call('observe_scene', {})
        report['observation'] = world
        report['left_tool'] = client.call('get_arm_pose', {'side': 'left'})
        report['right_tool'] = client.call('get_arm_pose', {'side': 'right'})
        if 100 in world['state']['arm_state'][:4]:
            world = client.call('observe_scene', {})
            step = {'side': 'left', 'positions_rad': [world['state']['positions'][n] for n in mapping['groups']['left_arm']],
                    'duration_s': 1.}
            plan = client.call('prepare_skill', {'skill_id': 'gento.joint_sequence.v1', 'observation_id': world['observation_id'],
                'steps': [step], 'constraints': {'allowed_parts': ['left_arm']}})
            task = client.call('start_skill', {'plan_id': plan['plan_id'], 'request_id': 'fault_gate_' + uuid.uuid4().hex})
            terminal = client.wait_task(task['execution_id'], timeout_s=5)
            assert terminal['status'] == 'failed' and terminal['error']['code'] == 'controller_fault', terminal
            assert terminal['command_count'] == 0, terminal
            report['fault_gate_episode'] = client.call('export_episode', {'execution_id': task['execution_id']})
            try:
                transport.execute('fault_gate_' + uuid.uuid4().hex, [step], ['left_arm'], world['state']['positions'])
            except AgentError as exc:
                assert exc.code == 'controller_fault', exc.payload()
                report['robot_side_fault_gate'] = exc.payload()
            else:
                raise RuntimeError('Expected robot-side fault rejection')
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for name in ('status', 'faults'):
        with opener.open('http://10.252.54.98:8080/api/v1/robot/' + name, timeout=3) as response:
            report['official_' + name] = json.load(response)
    report['after'] = transport.snapshot()
    try:
        require_feedback(report['after'], movable=True)
        report['motion_ready'] = True
        report['motion_blocker'] = None
    except ControlError as error:
        report['motion_ready'] = False
        report['motion_blocker'] = error.payload()
    diagnostics_before = before['transport_diagnostics']
    diagnostics_after = report['after']['transport_diagnostics']
    assert diagnostics_before['samples_sent'] == diagnostics_after['samples_sent']
    assert diagnostics_before['input_requests'] == diagnostics_after['input_requests']
    assert diagnostics_before['gripper_samples_sent'] == diagnostics_after['gripper_samples_sent']
    report['software_observation_link_verified'] = True
    report['motion_commands_sent'] = 0
    path = args.output or run / 'agent_link_check.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'report': str(path), 'joint_count': len(report['after']['positions']),
        'motion_commands_sent': 0, 'input_requests': 0, 'robot_state': report['after']['arm_state'],
        'motion_ready': report['motion_ready'], 'motion_blocker': report['motion_blocker'],
        'diagnostics': diagnostics_after}, ensure_ascii=False))


if __name__ == '__main__':
    main()
