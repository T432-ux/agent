#!/usr/bin/env python3
"""Set DM command direction while Tool/Teleop are stopped; never start a device."""
import argparse
import copy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import sys
import uuid

LIBEXEC = Path('/opt/kernelmind/apex_tool/libexec')


def require_stopped(manager, inspect_container, prefix):
    for unit in ('apex-tool-overlay.service', 'apex-teleop.service'):
        result = manager.systemctl('show', unit, '--property=LoadState,ActiveState,MainPID')
        state = dict(line.split('=', 1) for line in result.stdout.splitlines() if '=' in line)
        if unit == 'apex-teleop.service' and state.get('LoadState') == 'not-found':
            continue  # Common Runtime Teleop is checked through Docker below.
        if (result.returncode or state.get('LoadState') != 'loaded'
                or state.get('ActiveState') not in ('inactive', 'failed')
                or state.get('MainPID') != '0'):
            raise RuntimeError(f'Stop {unit} in the UI first; unknown/running state is refused')
    for name in ('apex-tool-module', prefix + '-tool', prefix + '-teleop'):
        item = inspect_container(name)
        if item is not None:
            state = item.get('State', {})
            if state.get('Running') is not False or state.get('Restarting') is not False:
                raise RuntimeError(f'Container {name} is running or its state is unknown; stop it first')


def configure(manager, validate, inspect_container, prefix, side='both', inverted=True):
    flags = [name + '_command_inverted' for name in
             (('left', 'right') if side == 'both' else (side,))]
    if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,60}', prefix):
        raise RuntimeError('Invalid Core container prefix')
    for profile in ('dm_direct', 'dm_bridge'):
        if any(type(manager.factory['profiles'][profile].get(flag)) is not bool
               for flag in ('left_command_inverted', 'right_command_inverted')):
            raise RuntimeError('Install Tool 1.1.7.96 or a compatible direction-capable package first')

    original_systemctl = manager.systemctl
    def readonly_systemctl(*args):
        if not args or args[0] not in ('show', 'is-active'):
            raise OSError('This helper refuses every service start/stop/restart operation')
        return original_systemctl(*args)
    manager.systemctl = readonly_systemctl
    try:
        # The same locks as Core/Tool Apply prevent cooperative lifecycle races.
        with manager.lifecycle_guard(), manager.locked():
            require_stopped(manager, inspect_container, prefix)
            if not manager.config_file.is_file():
                raise RuntimeError('Existing Tool configuration is required; no selection will be created')
            raw = manager.read_file(manager.config_file)
            if raw.get('module') != 'tool' or raw.get('schema_version') != 1:
                raise RuntimeError('Unsupported stored Tool configuration')
            applied = manager.state()['applied_revision']
            if type(applied) is not int or applied < 1 or type(raw.get('revision')) is not int:
                raise RuntimeError('Invalid Tool revision metadata')
            expected_path = manager.root / f'generated/revisions/{applied:06d}'
            if manager.current.resolve(strict=True) != expected_path.resolve(strict=True):
                raise RuntimeError('Interrupted Apply detected; review Tool configuration before retrying')
            snapshot = manager.read_file(manager.current / 'snapshot.yaml')
            if snapshot.get('revision') != applied or raw['revision'] < applied:
                raise RuntimeError('Applied/candidate revision mismatch')
            current = validate(raw['config'], manager.factory)
            active = validate(snapshot['config'], manager.factory)
            if current['tool_type'] != 'dm' or current['transport'] not in ('direct', 'bridge'):
                raise RuntimeError('Current Tool selection must already be DM/direct or DM/bridge')
            profile = 'dm_' + current['transport']
            permitted = copy.deepcopy(active)
            permitted['profiles'][profile].update({flag: current['profiles'][profile][flag] for flag in flags})
            if current != permitted:
                raise RuntimeError('Unrelated pending changes exist; review/resolve them in the UI first')
            if raw['revision'] == applied and all(current['profiles'][profile][flag] is inverted for flag in flags):
                return {'status': 'already_set', 'profile': profile, 'revision': applied,
                        'directions': {flag: inverted for flag in flags}, 'driver_started': False}

            root = manager.root.resolve()
            backup_parent = root.parent / (root.name + '-support-backups')
            backup_parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            backup = backup_parent / (datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ_') + uuid.uuid4().hex[:8])
            shutil.copytree(root, backup, symlinks=True)
            backup.chmod(0o700)
            print(f'Configuration backup: {backup}', flush=True)
            normalized = manager.initialize()
            if normalized['config'] != current:
                raise RuntimeError('Unexpected schema migration; backup preserved, no Apply performed')
            before, config = manager.candidate({'base_revision': normalized['revision'], 'patch': {
                'profiles': {profile: {flag: inverted for flag in flags}}}})
            saved = manager.save(before, config)
            require_stopped(manager, inspect_container, prefix)
            result = manager.apply({'revision': saved['revision'], 'confirm': True})
            if result['restarted'] or result['runtime_state'] != 'stopped':
                raise RuntimeError('Unexpected runtime state; verify the device before continuing')
            verified = validate(manager.read_file(manager.current / 'snapshot.yaml')['config'], manager.factory)
            if verified != config or manager.state()['applied_revision'] != saved['revision']:
                raise RuntimeError('Applied configuration verification failed; backup preserved')
            receipt = {'status': 'applied_while_stopped', 'profile': profile,
                       'previous_applied_revision': applied, 'revision': saved['revision'],
                       'directions': {flag: inverted for flag in flags},
                       'backup': str(backup), 'driver_started': False}
            (backup / 'support-result.json').write_text(json.dumps(receipt, indent=2) + '\n')
            return receipt
    finally:
        manager.systemctl = original_systemctl


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--side', choices=('both', 'left', 'right'), default='both')
    parser.add_argument('--normal', action='store_true', help='Set the selected side(s) back to normal mapping')
    args = parser.parse_args()
    try:
        if os.geteuid() != 0:
            raise RuntimeError('Run with: sudo python3 dm_gripper_reverse.py')
        if not (LIBEXEC / 'tool_config_provider.py').is_file():
            raise RuntimeError('Tool configuration provider missing; install the new Tool package first')
        sys.path.insert(0, str(LIBEXEC))
        from tool_config_provider import ToolConfig, drop_data_identity
        from tool_config_contract import validate
        from tool_runtime import STACK, inspect, read_env
        stack = read_env(STACK)
        prefix = stack.get('APEX_CONTAINER_PREFIX', 'apex')
        drop_data_identity()  # Use the deployment user's store, never root's HOME.
        def inspect_as_root(name):
            uid = os.geteuid()
            try:
                os.seteuid(0)
                return inspect(name)
            finally:
                os.seteuid(uid)
        result = configure(ToolConfig(), validate, inspect_as_root, prefix, args.side, not args.normal)
        print(json.dumps(result, indent=2))
        print('Done. Tool remains stopped. No robot/hand command was sent. Start Tool manually only when safe.')
        return 0
    except Exception as error:
        print(f'ERROR: {error}', file=sys.stderr)
        print('No service was started. If a revision was saved, review pending changes before retrying.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
