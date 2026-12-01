#!/usr/bin/env python3
"""Real client-loss test: request a same-pose hold, then stop task heartbeats."""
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
from gento_agent.transport import GentoTransport
from gento_agent.control import require_feedback


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--gripper-side', choices=['left', 'right'])
    parser.add_argument('--cancel-after-s', type=float)
    args = parser.parse_args()
    if args.output.exists():
        parser.error('Use a new evidence path')
    if args.cancel_after_s is not None and not .2 <= args.cancel_after_s <= .7:
        parser.error('cancel-after-s must be in [.2, .7]')
    mapping = json.loads((ROOT / 'config/joint_mapping.json').read_text())
    transport = GentoTransport(commands_enabled=True)
    before = transport.snapshot()
    require_feedback(before, movable=True)
    assert before['active_request'] is None
    rid = 'watchdog_' + uuid.uuid4().hex
    if args.gripper_side:
        from gento_agent.gripper import require_gripper
        require_gripper(before, args.gripper_side)
        step = dict(side=args.gripper_side, target_normalized=1., duration_s=3.)
        parts = [args.gripper_side + '_gripper']
    else:
        step = dict(side='left', positions_rad=[before['positions'][n] for n in mapping['groups']['left_arm']], duration_s=3.)
        parts = ['left_arm']
    accepted = transport.execute(rid, [step], parts, before['positions'])
    # GET /snapshot does not renew a task. Simulates a disconnected command
    # client while independently observing whether the onboard watchdog stops.
    began = time.monotonic()
    samples, deadline, cancelled = [], began + 5, False
    while time.monotonic() < deadline:
        time.sleep(.05)
        if args.cancel_after_s is not None and not cancelled and time.monotonic()-began >= args.cancel_after_s:
            transport.stop(rid)
            cancelled = True
        samples.append(transport.snapshot())
        if samples[-1]['active_request'] is None:
            break
    result = transport.task(rid)
    report = {'at_utc': datetime.now(timezone.utc).isoformat(), 'before': before,
              'gripper_side': args.gripper_side, 'cancel_requested': cancelled,
              'accepted': accepted, 'samples': samples, 'task': result,
              'max_joint_change_rad': max(abs(s['positions'][n]-v) for s in samples for n,v in before['positions'].items())}
    path = args.output
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2) + '\n')
    expected_status, expected_code = ('cancelled', 'cancelled') if cancelled else ('failed', 'client_watchdog')
    assert result['status'] == expected_status and result['error']['code'] == expected_code, result
    assert result['stop']['stop_confirmed'] is True, result
    print(json.dumps({'report': str(path), 'expected_stop_verified': True, 'stop': result['stop'],
                      'max_joint_change_rad': report['max_joint_change_rad']}))


if __name__ == '__main__':
    main()
