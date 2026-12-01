#!/usr/bin/env python3
"""Read wrist RealSense calibration on the robot without opening any streams.

Run where the devices are connected, with the robot's rs_camera_info.json.
This exports sensor readings and available factory profiles. It does not claim
that a different process publishes those profiles or that its depth is aligned.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path


def intrinsics_dict(profile):
    video = profile.as_video_stream_profile()
    k = video.get_intrinsics()
    return {
        'width': k.width, 'height': k.height, 'fps': profile.fps(),
        'format': str(profile.format()), 'stream': str(profile.stream_type()),
        'stream_index': profile.stream_index(),
        'matrix': [[k.fx, 0., k.ppx], [0., k.fy, k.ppy], [0., 0., 1.]],
        'distortion_model': str(k.model), 'distortion': list(k.coeffs),
    }


def extrinsics_dict(extrinsics):
    # rs2_extrinsics.rotation is COLUMN-major; translation is in meters.
    r, t = list(extrinsics.rotation), list(extrinsics.translation)
    if len(r) != 9 or len(t) != 3 or not all(math.isfinite(x) for x in r+t):
        raise ValueError('Invalid factory extrinsics')
    return {'target_from_source': [[r[j*3+i] for j in range(3)]+[t[i]] for i in range(3)]
            + [[0., 0., 0., 1.]],
            'from_frame': 'depth_optical', 'to_frame': 'color_optical',
            'translation_units': 'm', 'sdk_rotation_storage': 'column_major'}


def enumerate_devices(rs):
    """An unsupported MIPI device must not hide working USB wrist devices."""
    available = rs.context().query_devices()
    devices, errors = {}, []
    for index in range(len(available)):
        try:
            device = available[index]
            serial = device.get_info(rs.camera_info.serial_number)
            if serial in devices:
                raise ValueError('Duplicate device serial in SDK enumeration')
            devices[serial] = device
        except Exception as exc:
            errors.append({'device_index': index, 'error': type(exc).__name__+': '+str(exc)})
    return devices, errors


def configured_profiles(devices, streams):
    """Bind requested profiles to device serials without claiming active state."""
    import copy
    result = copy.deepcopy(devices)
    for key, device in result.items():
        if device.get('name') not in ('hand_left', 'hand_right'):
            continue
        stream = streams.get(key, {})
        if stream.get('name') != device['name'] or stream.get('publish') is not True or stream.get('depthEnable') is not True:
            raise ValueError('Stream configuration does not enable this identified wrist: '+key)
        for name in ('width', 'height', 'fps'):
            value = stream[name]
            if isinstance(value, bool) or str(value) != str(int(value)) or int(value) <= 0:
                raise ValueError('Invalid configured profile: '+name)
            device[name] = str(value)
    return result


def collect(rs, device_config):
    selected = [r for r in device_config.values() if r.get('name') in ('hand_left', 'hand_right')]
    if len(selected) != 2 or len({r['name'] for r in selected}) != 2:
        raise ValueError('Require exactly one left and one right wrist in device configuration')
    if len({str(r['SN']) for r in selected}) != 2:
        raise ValueError('Wrist serial numbers must differ')
    devices, enumeration_errors = enumerate_devices(rs)
    result = {'schema': 'g1_realsense_sensor_export_v1',
              'captured_at': datetime.now(timezone.utc).isoformat(),
              'librealsense_version': getattr(rs, '__version__', 'unknown'),
              'streams_opened': 0, 'device_options_written': 0,
              'publication_association_verified': False,
              'cameras': {}, 'errors': [], 'enumeration_errors': enumeration_errors}
    for config in selected:
        name, serial = config['name'], str(config['SN'])
        try:
            device = devices.get(serial)
            if device is None:
                raise ValueError('Configured serial not visible to this process')
            depth_profiles, color_profiles, scales = [], [], []
            for sensor in device.query_sensors():
                profiles = []
                for p in sensor.get_stream_profiles():
                    if p.stream_type() not in (rs.stream.depth, rs.stream.color):
                        continue
                    v = p.as_video_stream_profile()
                    if (v.width(), v.height(), p.fps()) == (int(config['width']), int(config['height']), int(config['fps'])):
                        profiles.append(p)
                ds = [p for p in profiles if p.stream_type() == rs.stream.depth and p.format() == rs.format.z16]
                cs = [p for p in profiles if p.stream_type() == rs.stream.color and p.format() == rs.format.rgb8]
                if ds:
                    scale = float(sensor.as_depth_sensor().get_depth_scale())
                    if not math.isfinite(scale) or not 0 < scale < .01:
                        raise ValueError('Invalid sensor depth unit')
                    scales.append(scale)
                depth_profiles.extend(ds)
                color_profiles.extend(cs)
            if len(depth_profiles) != 1 or len(color_profiles) != 1 or len(scales) != 1:
                raise ValueError('Native depth/RGB profile selection missing or ambiguous')
            depth, color = depth_profiles[0], color_profiles[0]
            result['cameras'][name] = {
                'serial': serial, 'name': device.get_info(rs.camera_info.name),
                'firmware': device.get_info(rs.camera_info.firmware_version),
                'depth_scale_m': scales[0],
                'depth_scale_source': 'device.depth_sensor.get_depth_scale',
                'depth': intrinsics_dict(depth), 'color': intrinsics_dict(color),
                'color_from_depth': extrinsics_dict(depth.get_extrinsics_to(color)),
                'profile_source': 'device_available_profile_not_active_publisher',
                'rgb_depth_registered': False, 'camera_to_robot_verified': False,
            }
        except Exception as exc:
            result['errors'].append({'camera': name, 'error': type(exc).__name__+': '+str(exc)})
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--devices', type=Path, required=True, help='Robot rs_camera_info.json')
    p.add_argument('--stream-config', type=Path, help='Inspected publisher profile configuration, keyed by camera ID')
    p.add_argument('--output', type=Path, required=True)
    args = p.parse_args()
    # No SDK imports or device access on --help. Never replace earlier evidence.
    if args.output.exists():
        p.error('Output exists; choose a new file')
    raw = args.devices.read_bytes()
    config = json.loads(raw)
    stream_raw = args.stream_config.read_bytes() if args.stream_config else None
    if stream_raw is not None:
        config = configured_profiles(config, json.loads(stream_raw))
    import pyrealsense2 as rs
    result = collect(rs, config)
    result['device_config_sha256'] = hashlib.sha256(raw).hexdigest()
    result['stream_config_sha256'] = hashlib.sha256(stream_raw).hexdigest() if stream_raw is not None else None
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('x') as f:
        json.dump(result, f, indent=2, allow_nan=False)
        f.write('\n')
    print(json.dumps({'output': str(args.output), 'cameras': list(result['cameras']),
                      'errors': result['errors'], 'streams_opened': 0}))
    return 1 if result['errors'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
