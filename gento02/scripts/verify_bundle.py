#!/usr/bin/env python3
"""Validate local Gento files, model references and native SDK without connecting."""
from __future__ import annotations

import argparse
from collections import Counter
import ctypes
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import platform
import sys
import xml.etree.ElementTree as ET
from verify_camera_materials import validate as validate_camera
from verify_gmsl_materials import validate as validate_gmsl

ROOT = Path(__file__).resolve().parents[1]


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def validate():
    errors = []
    imported = 0
    for name in ['robot_files.json', 'camera_tool_files.json', 'official_camera_files.json', 'control_sources.json', 'gripper_official_files.json', 'manipulation_official_files.json']:
        manifest = json.loads((ROOT / 'manifests' / name).read_text())
        for row in manifest['files']:
            path = ROOT / row['path']
            if not path.is_file() or path.stat().st_size != row['size'] or digest(path) != row['sha256']:
                errors.append('Imported file mismatch: ' + row['path'])
            imported += 1
    sdk = ROOT / 'sdk/Gento-SDK-4.7.1'
    sdk_files = 0
    for line in (sdk / 'SHA256SUMS').read_text().splitlines():
        expected, name = line.split(maxsplit=1)
        path = sdk / name.lstrip('*')
        if not path.is_file() or digest(path) != expected:
            errors.append('SDK file mismatch: ' + name)
        sdk_files += 1
    expected, name = (ROOT / 'sdk/Gento-SDK-4.7.1.tar.gz.sha256').read_text().split(maxsplit=1)
    archive_ok = digest(ROOT / 'sdk' / name.strip().lstrip('*')) == expected
    if not archive_ok:
        errors.append('SDK archive checksum mismatch')
    package = ROOT / 'assets/marvin_description'
    urdf_path = package / 'urdf/Gento_Luna_v3_680/Gento_Luna_v3_680.urdf'
    robot = ET.parse(urdf_path).getroot()
    links = {link.get('name') for link in robot.findall('link')}
    joints = robot.findall('joint')
    children = {joint.find('child').get('link') for joint in joints}
    roots = sorted(links - children)
    adjacency = {name: [] for name in links}
    for joint in joints:
        parent = joint.find('parent').get('link')
        child = joint.find('child').get('link')
        if parent not in links or child not in links:
            errors.append('Invalid joint links: ' + joint.get('name'))
        else:
            adjacency[parent].append(child)
    reached, stack = set(), list(roots)
    while stack:
        node = stack.pop()
        if node in reached:
            errors.append('URDF repeated child/cycle: ' + node)
            continue
        reached.add(node)
        stack.extend(adjacency[node])
    if roots != ['base_link'] or reached != links or len(joints) != len(links) - 1:
        errors.append('URDF is not one connected base_link tree')
    meshes = sorted({mesh.get('filename') for mesh in robot.iter('mesh')})
    for ref in meshes:
        if ref.startswith('package://marvin_description/'):
            path = package / ref.removeprefix('package://marvin_description/')
        elif '://' not in ref:
            path = urdf_path.parent / ref
        else:
            errors.append('Unsupported mesh URI: ' + ref)
            continue
        if not path.is_file():
            errors.append('Missing URDF mesh: ' + ref)
    mjcf = []
    for path in sorted((package / 'mjcf/Gento_Luna_v3_680').glob('*.xml')):
        tree = ET.parse(path).getroot()
        compiler = tree.find('compiler')
        options = compiler.attrib if compiler is not None else {}
        count = 0
        for element in tree.iter():
            ref = element.get('file')
            if not ref:
                continue
            directory = ''
            if element.tag == 'mesh':
                directory = options.get('meshdir', options.get('assetdir', ''))
            elif element.tag == 'texture':
                directory = options.get('texturedir', options.get('assetdir', ''))
            resolved = path.parent / directory / ref
            if not resolved.is_file():
                errors.append('Missing MJCF asset/include: ' + str(resolved.relative_to(ROOT)))
            count += 1
        mjcf.append({'file': path.name, 'file_references': count})
    library = sdk / ('dist_aarch64/libGentoSDKPY.so' if platform.machine() in {'aarch64', 'arm64'}
                     else 'PYTHON_SDK/libGentoSDKPY.so')
    version = None
    try:
        native = ctypes.CDLL(str(library))
        get_version = native.FX_L1_System_GetSDKVersion
        get_version.argtypes = []
        get_version.restype = ctypes.c_uint32
        raw = get_version()
        version = '.'.join(str(n) for n in ((raw >> 16) & 255, (raw >> 8) & 255, raw & 255))
        if version != '4.7.1':
            errors.append('Unexpected native SDK version: ' + version)
    except (OSError, AttributeError) as error:
        errors.append('Native SDK: ' + str(error))
    camera = validate_camera()
    errors.extend(camera['errors'])
    gmsl = validate_gmsl()
    errors.extend(gmsl['errors'])
    return {
        'checked_at_utc': datetime.now(timezone.utc).isoformat(),
        'ok': not errors, 'scope': 'local_files_and_sdk_loading_only',
        'robot_connected': False, 'motion_commands_sent': 0,
        'imported_files_checked': imported, 'sdk_files_checked': sdk_files,
        'sdk_archive_checksum_ok': archive_ok, 'native_sdk_version': version,
        'python': sys.version.split()[0], 'architecture': platform.machine(),
        'urdf': {'links': len(links), 'joint_types': dict(Counter(j.get('type') for j in joints)),
                 'root_links': roots, 'unique_mesh_references': len(meshes)},
        'mjcf': mjcf, 'camera': camera, 'gmsl': gmsl, 'errors': errors,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    result = validate()
    text = json.dumps(result, ensure_ascii=False, indent=2) + '\n'
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text)
    print(text, end='')
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
