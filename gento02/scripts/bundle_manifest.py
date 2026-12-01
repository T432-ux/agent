#!/usr/bin/env python3
"""Write or verify the Gento bundle inventory, excluding live runtime data."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / 'manifests/bundle_files.json'
EXCLUDED = {'.runtime', 'runs', '__pycache__', '.pytest_cache', '.ruff_cache'}


def inventory():
    rows = []
    for path in sorted(ROOT.rglob('*')):
        relative = path.relative_to(ROOT)
        if path == MANIFEST or set(relative.parts) & EXCLUDED or path.suffix == '.pyc':
            continue
        if not path.is_file():
            continue
        digest = hashlib.sha256()
        with path.open('rb') as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(block)
        rows.append({'path': relative.as_posix(), 'size': path.stat().st_size, 'sha256': digest.hexdigest()})
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write', action='store_true')
    args = parser.parse_args()
    rows = inventory()
    if args.write:
        value = {'created_at_utc': datetime.now(timezone.utc).isoformat(),
            'purpose': 'Gento implementation, official resources and verification evidence; shared G1 code stays in workspace',
            'excluded_directories': sorted(EXCLUDED), 'excluded_files': ['*.pyc', 'manifests/bundle_files.json'],
            'files': rows}
        MANIFEST.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')
    else:
        expected = json.loads(MANIFEST.read_text())['files']
        if expected != rows:
            old = {r['path']: r for r in expected}
            new = {r['path']: r for r in rows}
            changed = sorted(p for p in old.keys() | new.keys() if old.get(p) != new.get(p))
            print(json.dumps({'ok': False, 'changed': changed}))
            return 1
    print(json.dumps({'ok': True, 'mode': 'write' if args.write else 'verify', 'files': len(rows)}))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
