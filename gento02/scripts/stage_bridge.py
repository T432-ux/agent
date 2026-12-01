#!/usr/bin/env python3
"""Stage the bridge only. Does not start a service or issue robot commands."""
import argparse
import io
import json
import os
from pathlib import Path
import secrets
import shlex
import subprocess
import tarfile

ROOT = Path(__file__).resolve().parents[1]
REMOTE = '/home/user/.local/share/gento02-agent'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--control-path', required=True)
    args = parser.parse_args()
    runtime = ROOT / '.runtime'
    runtime.mkdir(mode=0o700, exist_ok=True)
    token_file = runtime / 'bridge-token'
    if not token_file.exists():
        fd = os.open(token_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, 'w') as stream:
            stream.write(secrets.token_hex(32) + '\n')
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode='w') as tar:
        for path in sorted((ROOT / 'gento_agent').glob('*.py')):
            tar.add(path, arcname='gento_agent/' + path.name)
        tar.add(ROOT / 'config/joint_mapping.json', arcname='joint_mapping.json')
        tar.add(token_file, arcname='bridge-token')
        tar.add(ROOT / 'scripts/robot_bridge.sh', arcname='robot_bridge.sh')
        tar.add(ROOT / 'scripts/robot_vision.sh', arcname='robot_vision.sh')
        tar.add(ROOT / 'native', arcname='native')
    ssh = ['ssh', '-S', args.control_path, '-o', 'StrictHostKeyChecking=yes', '-o',
           'UserKnownHostsFile=' + str(ROOT / 'config/ssh_known_hosts'), 'user@10.252.54.98']
    subprocess.run(ssh + ['mkdir -p ' + shlex.quote(REMOTE)], check=True)
    subprocess.run(ssh + ['tar -xf - -C ' + shlex.quote(REMOTE)], input=archive.getvalue(), check=True)
    print(json.dumps({'staged': REMOTE, 'token_file': str(token_file), 'commands_sent': 0}))


if __name__ == '__main__':
    main()
