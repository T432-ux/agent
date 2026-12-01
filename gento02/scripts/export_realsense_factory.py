#!/usr/bin/env python3
"""Read local robot RealSense factory calibration through its installed official C SDK.

Does not open/start streams, set options, reset devices, or write calibration.
Device discovery explicitly disables DDS. Output is keyed by device serial,
never assigned to a Gento camera slot without independent mounting evidence.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import shlex
import subprocess

ROOT = Path(__file__).resolve().parents[1]
REMOTE = r'''
import ctypes as C
from contextlib import ExitStack
from datetime import datetime, timezone
import hashlib, json, socket
from pathlib import Path

library = Path('/opt/ros/jazzy/lib/aarch64-linux-gnu/librealsense2.so').resolve()
lib = C.CDLL(str(library))
P, I, F, S = C.c_void_p, C.c_int, C.c_float, C.c_char_p
EP = C.POINTER(P)
class Intrinsics(C.Structure):
    _fields_ = [('width',I),('height',I),('ppx',F),('ppy',F),('fx',F),('fy',F),
                ('model',I),('coeffs',F*5)]
class Extrinsics(C.Structure):
    _fields_ = [('rotation',F*9),('translation',F*3)]

def bind(name, result, args, error=True):
    f = getattr(lib, 'rs2_'+name)
    f.restype = result
    f.argtypes = args + ([EP] if error else [])
    if not error:
        return f
    def call(*values):
        e = P()
        value = f(*values, C.byref(e))
        if e:
            message = error_message(e).decode()
            free_error(e)
            raise RuntimeError(name+': '+message)
        return value
    return call

error_message = bind('get_error_message', S, [P], False)
free_error = bind('free_error', None, [P], False)
version = bind('get_api_version', I, [])()
create_context = bind('create_context_ex', P, [I,S])
query_devices = bind('query_devices', P, [P])
device_count = bind('get_device_count', I, [P])
create_device = bind('create_device', P, [P,I])
supports_info = bind('supports_device_info', I, [P,I])
get_info = bind('get_device_info', S, [P,I])
info_name = bind('camera_info_to_string', S, [I], False)
query_sensors = bind('query_sensors', P, [P])
sensor_count = bind('get_sensors_count', I, [P])
create_sensor = bind('create_sensor', P, [P,I])
is_sensor = bind('is_sensor_extendable_to', I, [P,I])
depth_scale = bind('get_depth_scale', F, [P])
get_profiles = bind('get_stream_profiles', P, [P])
profile_count = bind('get_stream_profiles_count', I, [P])
get_profile = bind('get_stream_profile', P, [P,I])
is_profile = bind('stream_profile_is', I, [P,I])
profile_data = bind('get_stream_profile_data', None, [P]+[C.POINTER(I)]*5)
get_intrinsics = bind('get_video_stream_intrinsics', None, [P,C.POINTER(Intrinsics)])
get_extrinsics = bind('get_extrinsics', None, [P,P,C.POINTER(Extrinsics)])
stream_name = bind('stream_to_string', S, [I], False)
format_name = bind('format_to_string', S, [I], False)
distortion_name = bind('distortion_to_string', S, [I], False)
deletes = {name:bind('delete_'+name,None,[P],False)
           for name in ['context','device_list','device','sensor_list','sensor','stream_profiles_list']}

devices = []
with ExitStack() as stack:
    def own(kind, pointer):
        stack.callback(deletes[kind], pointer)
        return pointer
    ctx = own('context',create_context(version,b'{"inherit":false,"dds":{"enabled":false}}'))
    listing = own('device_list',query_devices(ctx))
    for d in range(device_count(listing)):
        device = own('device',create_device(listing,d))
        # Enum values from the installed rs_sensor.h; only stable identity fields.
        info = {info_name(k).decode():get_info(device,k).decode()
                for k in [0,1,2,4,7,8,9,10,11,12,15] if supports_info(device,k)}
        row = {'device_info':info,'video_profiles':[], 'profiles_without_intrinsics':[],
               'internal_extrinsics':[],
               'robot_mount':None, 'camera_to_robot_extrinsics':None}
        sensors = own('sensor_list',query_sensors(device))
        representatives = {}
        for s in range(sensor_count(sensors)):
            sensor = own('sensor',create_sensor(sensors,s))
            if is_sensor(sensor,7):  # RS2_EXTENSION_DEPTH_SENSOR
                row['depth_scale_m_per_unit'] = depth_scale(sensor)
            profiles = own('stream_profiles_list',get_profiles(sensor))
            for p in range(profile_count(profiles)):
                profile = get_profile(profiles,p)
                if not is_profile(profile,15):  # RS2_EXTENSION_VIDEO_PROFILE
                    continue
                stream,format_,index,uid,fps = [I() for _ in range(5)]
                profile_data(profile,*[C.byref(v) for v in [stream,format_,index,uid,fps]])
                intr = Intrinsics()
                name = stream_name(stream.value).decode()
                try:
                    get_intrinsics(profile,C.byref(intr))
                except RuntimeError as error:
                    if 'No intrinsics are available for this stream profile' not in str(error):
                        raise
                    row['profiles_without_intrinsics'].append({
                        'stream':name,'stream_index':index.value,
                        'format':format_name(format_.value).decode(),'fps':fps.value,
                        'error':str(error)})
                    continue
                key = name+':'+str(index.value)
                representatives.setdefault(key,profile)
                row['video_profiles'].append({
                    'stream':name,'stream_index':index.value,'format':format_name(format_.value).decode(),
                    'fps':fps.value,'width':intr.width,'height':intr.height,
                    'fx':intr.fx,'fy':intr.fy,'cx':intr.ppx,'cy':intr.ppy,
                    'distortion_model':distortion_name(intr.model).decode(),
                    'distortion_model_id':intr.model,'coefficients':list(intr.coeffs)})
        for origin,a in representatives.items():
            for target,b in representatives.items():
                if origin == target:
                    continue
                extr = Extrinsics()
                get_extrinsics(a,b,C.byref(extr))
                row['internal_extrinsics'].append({
                    'from':origin,'to':target,
                    'rotation_column_major':list(extr.rotation),
                    'rotation_matrix_rows':[[extr.rotation[c*3+r] for c in range(3)] for r in range(3)],
                    'translation_m':list(extr.translation)})
        devices.append(row)

print(json.dumps({
    'captured_at_utc':datetime.now(timezone.utc).isoformat(),'host':socket.gethostname(),
    'source':'official installed librealsense C API; device-resident calibration',
    'library':str(library),'library_sha256':hashlib.sha256(library.read_bytes()).hexdigest(),
    'api_version':version,'dds_discovery':False,'streams_started':0,'options_changed':0,
    'units':{'intrinsics':'pixels','translation':'metres','rotation':'dimensionless'},
    'transform_convention':'p_to = rotation_matrix_rows @ p_from + translation_m',
    'scope':'device internal calibration only; physical Gento camera slots not assigned',
    'devices':devices}))
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', default='user@10.252.54.98')
    parser.add_argument('--control-path')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise SystemExit('Use a new output path to preserve earlier calibration exports')
    ssh = ['ssh', '-o', 'StrictHostKeyChecking=yes', '-o',
           'UserKnownHostsFile='+str(ROOT/'config/ssh_known_hosts')]
    if args.control_path:
        ssh += ['-S',args.control_path,'-o','BatchMode=yes']
    ssh += [args.host,'bash -lc '+shlex.quote('source /opt/ros/jazzy/setup.bash\npython3 -')]
    result = subprocess.run(ssh,input=REMOTE,capture_output=True,text=True,timeout=60)
    if result.returncode:
        raise SystemExit(result.stderr[-4000:])
    report = json.loads(result.stdout)
    if not report['devices'] or any(not d['video_profiles'] for d in report['devices']):
        raise SystemExit('No complete local device calibration was returned')
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({'output':str(args.output),'devices':[
        {'info':d['device_info'],'video_profiles':len(d['video_profiles']),
         'internal_extrinsics':len(d['internal_extrinsics'])} for d in report['devices']]}))


if __name__ == '__main__':
    main()
