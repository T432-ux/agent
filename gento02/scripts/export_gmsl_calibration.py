#!/usr/bin/env python3
"""Read S56/SHW5G EEPROM and decode the pinned official sgMIX storage layout.

Only V4L2 --get-ctrl=eeprom_data is used. No I2C scanning, register writes,
capture ownership, firmware update, or camera configuration is performed.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import struct
import subprocess
import zlib

ROOT = Path(__file__).resolve().parents[1]
OFFICIAL_COMMIT = '81dc1d6284a26f85fdda3a6664b02bfb296ed6ed'
REMOTE = r'''
from pathlib import Path
import hashlib, json, re, socket, subprocess
from datetime import datetime, timezone
rows=[]
for p in sorted(Path('/sys/class/video4linux').glob('video*/name')):
    name=p.read_text().strip()
    if not re.search(r'\btj_(s56|shw5g)\b', name):
        continue
    device='/dev/'+p.parent.name
    command=['v4l2-ctl','-d',device,'--get-ctrl=eeprom_data']
    outputs=[subprocess.check_output(command,text=True,timeout=8) for _ in range(2)]
    match=re.fullmatch(r"eeprom_data: '([0-9a-fA-F]+)'\s*",outputs[0])
    if not match or outputs[0]!=outputs[1]:
        raise RuntimeError('Invalid or changing EEPROM read: '+device)
    raw=bytes.fromhex(match[1])
    rows.append({'device':device,'name':name,'command':command,'stdout':outputs[0],
                 'repeat_read_identical':True,'bytes':len(raw),
                 'sha256':hashlib.sha256(raw).hexdigest(),'hex':raw.hex()})
modules={}
base=Path('/proc/device-tree/tegra-camera-platform/modules')
for module in sorted(base.glob('module0[0-5]')):
    modules[module.name]={str(p.relative_to(module)):p.read_bytes().rstrip(b'\0').decode(errors='replace')
                          for p in module.rglob('*') if p.is_file()}
print(json.dumps({'captured_at_utc':datetime.now(timezone.utc).isoformat(),'host':socket.gethostname(),
                   'method':'V4L2 read-only eeprom_data control','configuration_changes':0,
                   'device_tree_modules':modules,'devices':rows}))
'''


def checksum(raw, start, end, address, *, optional=False):
    block = raw[start:end]
    stored = raw[address:address+4]
    if len(stored) != 4:
        raise ValueError('Truncated EEPROM CRC')
    if optional and all(b == 255 for b in block+stored):
        return {'status':'absent', 'range':[start,end], 'crc_address':address}
    expected = struct.unpack('<I',stored)[0]
    actual = zlib.crc32(block)
    if actual != expected:
        raise ValueError(f'CRC mismatch at 0x{address:04x}: {actual:08x} != {expected:08x}')
    return {'status':'passed','range':[start,end],'crc_address':address,
            'stored':f'{expected:08x}','computed':f'{actual:08x}'}


def parse_module(raw):
    if len(raw) < 0x284:
        raise ValueError('The official camera layout requires at least 644 EEPROM bytes')
    checks={name:checksum(raw,start,end,address,optional=optional) for name,start,end,address,optional in [
        ('image',0,0x1c,0x1c,False),('lens',0x20,0x3c,0x3c,False),
        ('reprojection',0x40,0x5c,0x5c,False),('left_intrinsics',0x60,0x11c,0x11c,False),
        ('right_intrinsics',0x160,0x217,0x217,True),('stereo',0x220,0x280,0x280,True)]}
    serial_bytes=re.split(b'[\x00\xff]',raw[0x120:0x141],maxsplit=1)[0]
    if not serial_bytes or len(serial_bytes)>32:
        raise ValueError('Invalid device serial length')
    checks['serial']=checksum(raw,0x120,0x120+len(serial_bytes),0x141)
    serial=serial_bytes.decode('ascii')
    width,height,model=struct.unpack_from('<HHB',raw,0x60)
    if width <= 0 or height <= 0 or model not in (1,2):
        raise ValueError('Unsupported dimensions or camera distortion model')

    def intrinsics(base,distortion):
        fx,fy,cx,cy=struct.unpack_from('<4d',raw,base)
        if not all(math.isfinite(v) for v in [fx,fy,cx,cy]) or min(fx,fy)<=0:
            raise ValueError('Invalid intrinsic matrix')
        count=8 if model==1 else 4
        offset=distortion if model==1 else distortion+64
        coeffs=list(struct.unpack_from('<'+str(count)+'d',raw,offset))
        if not all(math.isfinite(v) for v in coeffs):
            raise ValueError('Invalid active distortion coefficients')
        return {'width':width,'height':height,'model_id':model,
                'distortion_model':'rational_polynomial' if model==1 else 'equidistant',
                'fx':fx,'fy':fy,'cx':cx,'cy':cy,
                'K':[[fx,0,cx],[0,fy,cy],[0,0,1]],'D':coeffs,
                'coefficient_order':['k1','k2','p1','p2','k3','k4','k5','k6'] if model==1
                                    else ['k1','k2','k3','k4'],
                'unit':'pixel','image_orientation':'native_sensor'}

    left=intrinsics(0x65,0x85)
    right=intrinsics(0x160,0x180) if checks['right_intrinsics']['status']=='passed' else None
    stereo=None
    if checks['stereo']['status']=='passed':
        if right is None:
            raise ValueError('Stereo extrinsics exist without valid right intrinsics')
        values=struct.unpack_from('<12d',raw,0x220)
        if not all(math.isfinite(v) for v in values):
            raise ValueError('Invalid stereo transform')
        R=[list(values[i:i+3]) for i in (0,3,6)]
        if any(abs(sum(R[i][k]*R[j][k] for k in range(3))-(i==j))>1e-6
               for i in range(3) for j in range(3)):
            raise ValueError('Stereo rotation is not orthonormal')
        t=list(values[9:])
        stereo={'rotation_matrix_rows':R,'translation_mm':t,
                'translation_m':[v*.001 for v in t],
                'baseline_m':math.sqrt(sum(v*v for v in t))*.001,
                'source_order':'official EEPROM row-major R/T; camera-slot direction checked separately',
                'camera_to_robot_extrinsics':False}
    error=struct.unpack_from('<f',raw,0x40)[0]
    return {'serial':serial,'checksums':checks,'reprojection_error_px':error,
            'left':left,'right':right,'stereo':stereo,'camera_to_robot_extrinsics':None}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host',default='user@10.252.54.98')
    parser.add_argument('--control-path')
    parser.add_argument('--raw-input',type=Path,help='Decode a previously captured raw JSON without connecting')
    parser.add_argument('--output',type=Path,required=True,help='New output directory')
    args=parser.parse_args()
    if args.output.exists():
        raise SystemExit('Use a new output directory')
    if args.raw_input:
        report=json.loads(args.raw_input.read_text())
    else:
        ssh=['ssh','-o','StrictHostKeyChecking=yes','-o','UserKnownHostsFile='+str(ROOT/'config/ssh_known_hosts')]
        if args.control_path:
            ssh+=['-S',args.control_path,'-o','BatchMode=yes']
        result=subprocess.run(ssh+[args.host,'python3 -'],input=REMOTE,text=True,
                              capture_output=True,timeout=60,check=True)
        report=json.loads(result.stdout)
    if not report['devices']:
        raise SystemExit('No local S56/SHW5G EEPROMs found')
    modules={}
    for device in report['devices']:
        data=bytes.fromhex(device['hex'])
        if hashlib.sha256(data).hexdigest()!=device['sha256'] or not device['repeat_read_identical']:
            raise ValueError('EEPROM source checksum/repeat read mismatch')
        parsed=parse_module(data)
        serial=parsed['serial']
        if serial in modules:
            if modules[serial]['eeprom_sha256']!=device['sha256']:
                raise ValueError('Conflicting EEPROMs for the same serial')
        else:
            modules[serial]={**parsed,'eeprom_sha256':device['sha256'],'devices':[]}
        modules[serial]['devices'].append(device['device'])
    decoded={'decoded_at_utc':datetime.now(timezone.utc).isoformat(),
             'source':'robot device EEPROM; official SENSING sgMIX public storage layout',
             'official_commit':OFFICIAL_COMMIT,
             'layout_header':'sdk/sensing-sgMIX-2.0.0/include/SG_CameraTypes.h',
             'native_vendor_parser_executed':False,'modules':modules}
    args.output.mkdir(parents=True)
    (args.output/'raw.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    (args.output/'calibration.json').write_text(json.dumps(decoded,ensure_ascii=False,indent=2,allow_nan=False)+'\n')
    for device in report['devices']:
        (args.output/(Path(device['device']).name+'.bin')).write_bytes(bytes.fromhex(device['hex']))
    print(json.dumps({'output':str(args.output),'modules':[
        {'serial':serial,'devices':m['devices'],'model':m['left']['distortion_model'],
         'stereo':m['stereo'] is not None,'all_present_blocks_crc_valid':True} for serial,m in modules.items()]}))


if __name__=='__main__':
    main()
