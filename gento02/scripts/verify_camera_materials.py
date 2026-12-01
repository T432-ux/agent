#!/usr/bin/env python3
"""Cross-check exported calibration against official CLI output, offline only."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]


def validate():
    errors = []
    checked_profiles = checked_extrinsics = evidence_files = 0
    evidence = json.loads((ROOT/'manifests/camera_evidence.json').read_text())
    for row in evidence['files']:
        path = ROOT/row['path']
        if (not path.is_file() or path.stat().st_size != row['size']
                or hashlib.sha256(path.read_bytes()).hexdigest() != row['sha256']):
            errors.append('Camera evidence hash mismatch: '+row['path'])
        evidence_files += 1
    raw = (ROOT/'config/calibration/realsense_enumerate_devices.txt').read_text()
    blocks = {}
    for block in raw.split('Device info:')[1:]:
        match = re.search(r'^\s*Serial Number\s*:\s*(\S+)',block,re.M)
        if match:
            blocks[match[1]] = block
    exported = json.loads((ROOT/'config/calibration/realsense_factory.json').read_text())
    serials = {d['device_info']['Serial Number'] for d in exported['devices']}
    if serials != set(blocks) or not serials:
        errors.append('Device serials differ between official CLI and C API export')

    def close(a,b,tolerance=1e-8):
        return math.isfinite(a) and math.isfinite(b) and abs(a-b) <= tolerance

    def stream_label(profile):
        return profile['stream'] + (' '+str(profile['stream_index']) if profile['stream_index'] else '')

    def extrinsic_label(key):
        name,index = key.rsplit(':',1)
        return name + (' '+index if index != '0' else '')

    for device in exported['devices']:
        serial = device['device_info']['Serial Number']
        block = blocks.get(serial,'')
        intrinsics = {}
        pattern = r' Intrinsic of "([^"]+)" / (\d+)x(\d+) / \{([^}]+)\}\n(.*?)(?=\n\s*Intrinsic of|\nExtrinsic Parameters:|\Z)'
        for match in re.finditer(pattern,block,re.S):
            name,width,height,formats,body = match.groups()
            fields = dict(re.findall(r'^\s*(Width|Height|PPX|PPY|Fx|Fy|Distortion|Coeffs):\s*([^\n]+)',body,re.M))
            for format_ in formats.split('/'):
                intrinsics[name,int(width),int(height),format_] = fields
        for p in device['video_profiles']:
            key = (stream_label(p),p['width'],p['height'],p['format'])
            fields = intrinsics.get(key)
            if not fields:
                errors.append(f'{serial}: profile absent from official CLI: {key}')
                continue
            for key2,field in [('fx','Fx'),('fy','Fy'),('cx','PPX'),('cy','PPY')]:
                if not close(p[key2],float(fields[field])):
                    errors.append(f'{serial} {key}: {key2} differs from official CLI')
            if p['distortion_model'] != fields['Distortion'].strip():
                errors.append(f'{serial} {key}: distortion model differs')
            coeffs = [float(x) for x in fields['Coeffs'].split()]
            if len(coeffs) != 5 or any(not close(a,b) for a,b in zip(coeffs,p['coefficients'])):
                errors.append(f'{serial} {key}: distortion coefficients differ')
            checked_profiles += 1
        cli_extrinsics = {}
        pattern = r'Extrinsic from "([^"]+)"\s+To\s+"([^"]+)"\s*:\s*Rotation Matrix:\s*([^\n]+)\n([^\n]+)\n([^\n]+)\s*Translation Vector:\s*([^\n]+)'
        for m in re.finditer(pattern,block):
            cli_extrinsics[m[1],m[2]] = ([[float(x) for x in m[i].split()] for i in [3,4,5]],
                                        [float(x) for x in m[6].split()])
        for e in device['internal_extrinsics']:
            key = (extrinsic_label(e['from']),extrinsic_label(e['to']))
            if key not in cli_extrinsics:
                errors.append(f'{serial}: transform absent from official CLI: {key}')
                continue
            R,t = cli_extrinsics[key]
            actual = e['rotation_matrix_rows']
            if any(not close(R[r][c],actual[r][c],5e-6) for r in range(3) for c in range(3)):
                errors.append(f'{serial} {key}: rotation differs from official CLI')
            if any(not close(a,b,1e-12) for a,b in zip(t,e['translation_m'])):
                errors.append(f'{serial} {key}: translation differs from official CLI')
            if any(not close(sum(actual[r][k]*actual[c][k] for k in range(3)),float(r==c),2e-6)
                   for r in range(3) for c in range(3)):
                errors.append(f'{serial} {key}: rotation is not orthonormal')
            if any(actual[r][c] != e['rotation_column_major'][3*c+r] for r in range(3) for c in range(3)):
                errors.append(f'{serial} {key}: matrix storage order differs')
            checked_extrinsics += 1
        if device.get('robot_mount') is not None or device.get('camera_to_robot_extrinsics') is not None:
            errors.append('Unverified RealSense mounting assignment: '+serial)

    capture = json.loads((ROOT/'observations/cameras_20261112/manifest.json').read_text())
    expected = {'head_left','head_right','wrist_left','wrist_right'}
    if set(capture['views']) != expected or not capture['ok']:
        errors.append('Four-camera read verification did not pass')
    for name,row in capture['views'].items():
        if not row['image_decoded'] or row['distinct_source_timestamps'] < 2:
            errors.append('Missing fresh decoded camera image: '+name)
    return {'ok':not errors,'evidence_files_checked':evidence_files,
            'realsense_devices':len(serials),'profiles_compared_to_official_cli':checked_profiles,
            'extrinsics_compared_to_official_cli':checked_extrinsics,
            'decoded_camera_views':len(capture['views']),'errors':errors}


if __name__ == '__main__':
    report = validate()
    print(json.dumps(report,ensure_ascii=False,indent=2))
    raise SystemExit(0 if report['ok'] else 1)
