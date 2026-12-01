#!/usr/bin/env python3
"""Execute a current-pose hold or a <=0.01 rad wrist out-and-back acceptance trial.

Requires an already enabled, fault-free, stationary robot. Never clears faults,
enables servos, homes, or changes persistent robot configuration.
"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT.parent / 'src')]
os.environ.setdefault('GENTO_BRIDGE_TOKEN_FILE', str(ROOT / '.runtime/bridge-token'))
from gpt_g1.agent_client import ServiceClient
from gento_agent.transport import GentoTransport
from gento_agent.control import require_feedback


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--side', choices=('left', 'right'), default='left')
    parser.add_argument('--delta-rad', type=float, default=0.)
    parser.add_argument('--execute', action='store_true')
    parser.add_argument('--cancel-after-s', type=float)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if args.output and args.output.exists():
        parser.error('Use a new evidence path')
    if not args.execute or not 0 <= abs(args.delta_rad) <= .01:
        parser.error('--execute required; abs(delta-rad) must be <=0.01')
    if args.cancel_after_s is not None and not .2 <= args.cancel_after_s <= .8:
        parser.error('cancel-after-s must be in [.2, .8] during the initial hold')
    uid = uuid.uuid4().hex
    directory = ROOT / 'runs' / ('joint_trial_' + uid)
    report = {'at_utc': datetime.now(timezone.utc).isoformat(), 'side': args.side, 'delta_rad': args.delta_rad}
    mapping = json.loads((ROOT / 'config/joint_mapping.json').read_text())
    monitor = GentoTransport()
    before = monitor.snapshot()
    require_feedback(before, movable=True)
    report['before'] = before
    report['samples'] = []
    output = args.output or ROOT / 'observations/control_20261112' / ('trial_' + args.side + '_' + uid + '.json')
    try:
        with ServiceClient(ROOT.parent, directory, backend='gento-control', cameras=False) as client:
            world = client.call('observe_scene', {})
            original = [world['state']['positions'][n] for n in mapping['groups'][args.side + '_arm']]
            steps = [{'side': args.side, 'positions_rad': original, 'duration_s': 1.}]
            if args.delta_rad:
                moved = list(original)
                moved[6] += args.delta_rad
                steps.extend([{'side': args.side, 'positions_rad': moved, 'duration_s': 2.},
                              {'side': args.side, 'positions_rad': original, 'duration_s': 2.}])
            plan = client.call('prepare_skill', {'skill_id': 'gento.joint_sequence.v1',
                'observation_id': world['observation_id'], 'steps': steps,
                'constraints': {'allowed_parts': [args.side + '_arm']}})
            report['plan'] = plan
            task = client.call('start_skill', {'plan_id': plan['plan_id'], 'request_id': 'trial_' + uid})
            deadline = time.monotonic() + 25
            started = time.monotonic()
            cancelled = False
            try:
                while True:
                    report['samples'].append(monitor.snapshot())
                    task = client.call('get_task_status', {'execution_id': task['execution_id']})
                    if task['status'] in ('completed', 'failed', 'cancelled'):
                        break
                    if args.cancel_after_s is not None and not cancelled and time.monotonic() - started >= args.cancel_after_s:
                        client.call('cancel_task', {'execution_id': task['execution_id']})
                        report['cancel_requested'] = True
                        cancelled = True
                    if time.monotonic() > deadline:
                        raise RuntimeError('Trial exceeded 25 s')
                    time.sleep(.05)
            except BaseException:
                client.call('cancel_task', {'execution_id': task['execution_id']})
                client.wait_task(task['execution_id'], timeout_s=6)
                raise
            report['task'] = task
            report['episode'] = client.call('export_episode', {'execution_id': task['execution_id']})
            report['after'] = monitor.snapshot()
            name = mapping['groups'][args.side + '_arm'][6]
            report['wrist_peak_delta_rad'] = max(abs(s['positions'][name] - before['positions'][name]) for s in report['samples'])
            report['max_return_error_rad'] = max(abs(report['after']['positions'][n] - before['positions'][n]) for n in before['positions'])
    except BaseException as exc:
        report['exception'] = str(exc)
        raise
    finally:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
        print(json.dumps({'report': str(output), 'status': report.get('task', {}).get('status'),
            'error': report.get('task', {}).get('error'),
            'peak_delta_rad': report.get('wrist_peak_delta_rad'),
            'return_error_rad': report.get('max_return_error_rad')}), flush=True)
    expected = 'cancelled' if args.cancel_after_s is not None else 'completed'
    if report.get('task', {}).get('status') != expected:
        raise SystemExit(2)



if __name__ == '__main__':
    main()
