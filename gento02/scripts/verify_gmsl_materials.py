#!/usr/bin/env python3
"""Validate GMSL device calibration, provenance and recorded image-check evidence."""
import hashlib
import json
from pathlib import Path

from export_gmsl_calibration import parse_module

ROOT=Path(__file__).resolve().parents[1]


def validate():
    errors=[]
    files=0
    for name in ['sensing_official_files.json','gmsl_evidence.json']:
        for row in json.loads((ROOT/'manifests'/name).read_text())['files']:
            p=ROOT/row['path']
            if not p.is_file() or p.stat().st_size!=row['size'] or hashlib.sha256(p.read_bytes()).hexdigest()!=row['sha256']:
                errors.append('GMSL evidence/source mismatch: '+row['path'])
            files+=1
    base=ROOT/'config/calibration/gmsl_factory'
    raw=json.loads((base/'raw.json').read_text())
    modules=json.loads((base/'calibration.json').read_text())['modules']
    for device in raw['devices']:
        data=bytes.fromhex(device['hex'])
        if hashlib.sha256(data).hexdigest()!=device['sha256'] or not device['repeat_read_identical']:
            errors.append('EEPROM raw hash/repeated read mismatch: '+device['device'])
        try:
            parsed=parse_module(data)
            stored=modules[parsed['serial']]
            if any(stored[k]!=v for k,v in parsed.items()):
                errors.append('EEPROM decoded values mismatch: '+parsed['serial'])
        except (ValueError,KeyError) as exc:
            errors.append(str(exc))
    check=json.loads((ROOT/'observations/gmsl_calibration_check_20261112/report.json').read_text())
    selected=check['selected']
    if not check['ok'] or not selected['passes_image_check'] or sum(r['passes_image_check'] for r in check['candidates'])!=1:
        errors.append('Factory stereo mapping not uniquely verified by image check')
    if selected['epipolar_median_px']>=1.5 or selected['positive_depth_fraction']<=.9:
        errors.append('Stereo image check exceeds configured residual/depth bounds')
    index=json.loads((ROOT/'config/calibration/index.json').read_text())
    for slot,row in check['views'].items():
        actual=index['views'][slot]
        if actual['official_intrinsics']!=row['native_intrinsics'] or actual['device_serial']!=row['device_serial']:
            errors.append('Active camera index does not use EEPROM intrinsics: '+slot)
        if actual['camera_to_robot_extrinsics'] is not None:
            errors.append('Unverified camera-to-robot transform was populated: '+slot)
    return {'ok':not errors,'source_and_evidence_files_checked':files,
            'eeprom_reads':len(raw['devices']),'physical_modules':len(modules),
            'camera_intrinsics':4,'factory_stereo_baseline_m':modules['I08291093']['stereo']['baseline_m'],
            'stereo_source_skew_ms':check['source_timestamp_skew_ns']/1e6,
            'stereo_epipolar_median_px':selected['epipolar_median_px'],'errors':errors}


if __name__=='__main__':
    report=validate()
    print(json.dumps(report,ensure_ascii=False,indent=2))
    raise SystemExit(0 if report['ok'] else 1)
