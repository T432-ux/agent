#!/usr/bin/env python3
"""Copy selected robot files over SSH and verify hashes; never start services."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import shlex
import shutil
import subprocess
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
REMOTE = r'''
import hashlib, io, json, os, sys, tarfile
from datetime import datetime, timezone
from pathlib import Path
plan = json.loads(sys.argv[1])
files = {}
for selection in plan['selections']:
    source = Path(selection['source'])
    target = selection['destination']
    if not source.exists():
        raise SystemExit('Missing source: ' + str(source))
    candidates = sorted(source.rglob('*')) if source.is_dir() else [source]
    for item in candidates:
        if not item.is_file() or '__pycache__' in item.parts:
            continue
        if item.suffix in {'.pyc', '.pyo'}:
            continue
        rel = str(item.relative_to(source)) if source.is_dir() else ''
        name = target + ('/' + rel if rel else '')
        if name in files and files[name] != item:
            raise SystemExit('Duplicate destination: ' + name)
        files[name] = item
manifest = {
    'host': os.uname().nodename,
    'architecture': os.uname().machine,
    'captured_at_utc': datetime.now(timezone.utc).isoformat(),
    'release_path': str(Path('/opt/kernelmind/apex/current').resolve()),
    'files': [],
}
with tarfile.open(fileobj=sys.stdout.buffer, mode='w|gz') as archive:
    for name, source in sorted(files.items()):
        data = source.read_bytes()
        info = tarfile.TarInfo(name)
        info.size = len(data)
        info.mode = source.stat().st_mode & 0o777
        info.mtime = int(source.stat().st_mtime)
        archive.addfile(info, io.BytesIO(data))
        manifest['files'].append({
            'path': name, 'source': str(source),
            'resolved_source': str(source.resolve()), 'size': len(data),
            'sha256': hashlib.sha256(data).hexdigest(),
        })
    data = (json.dumps(manifest, ensure_ascii=False, indent=2) + '\n').encode()
    info = tarfile.TarInfo('manifests/' + plan['manifest_name'])
    info.size = len(data)
    info.mode = 0o644
    archive.addfile(info, io.BytesIO(data))
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plan', type=Path, required=True)
    parser.add_argument('--host', default='user@10.252.54.98')
    parser.add_argument('--control-path', help='Optional already authenticated SSH master socket')
    args = parser.parse_args()
    plan = json.loads(args.plan.read_text())
    manifest_name = plan['manifest_name']
    if Path(manifest_name).name != manifest_name:
        raise SystemExit('manifest_name must be a filename')
    ssh = ['ssh', '-o', 'StrictHostKeyChecking=yes', '-o',
           'UserKnownHostsFile=' + str(ROOT / 'config/ssh_known_hosts')]
    if args.control_path:
        ssh += ['-S', args.control_path, '-o', 'BatchMode=yes']
    ssh += [args.host, 'python3 -c ' + shlex.quote(REMOTE) + ' ' +
            shlex.quote(json.dumps(plan, ensure_ascii=False))]
    with tempfile.TemporaryDirectory(prefix='gento02-import-') as temp:
        temp = Path(temp)
        archive_path = temp / 'robot.tar.gz'
        with archive_path.open('wb') as output:
            subprocess.run(ssh, stdout=output, check=True)
        stage = temp / 'files'
        stage.mkdir()
        with tarfile.open(archive_path) as archive:
            for member in archive:
                path = PurePosixPath(member.name)
                if path.is_absolute() or '..' in path.parts or not member.isfile():
                    raise SystemExit('Unexpected archive entry: ' + member.name)
                target = stage / member.name
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.extractfile(member) as src, target.open('wb') as out:
                    shutil.copyfileobj(src, out)
                target.chmod(member.mode & 0o777)
        manifest = json.loads((stage / 'manifests' / manifest_name).read_text())
        for row in manifest['files']:
            source = stage / row['path']
            data = source.read_bytes()
            if len(data) != row['size'] or hashlib.sha256(data).hexdigest() != row['sha256']:
                raise SystemExit('Hash mismatch: ' + row['path'])
        for source in stage.rglob('*'):
            if source.is_file():
                target = ROOT / source.relative_to(stage)
                if target.exists() and target.read_bytes() != source.read_bytes():
                    raise SystemExit('Refusing to overwrite different local file: ' + str(target))
        for source in stage.rglob('*'):
            if source.is_file():
                target = ROOT / source.relative_to(stage)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
        print(json.dumps({'files': len(manifest['files']),
                          'bytes': sum(row['size'] for row in manifest['files']),
                          'manifest': 'manifests/' + manifest_name}, ensure_ascii=False))


if __name__ == '__main__':
    main()
