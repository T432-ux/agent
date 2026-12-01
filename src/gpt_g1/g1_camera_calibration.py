"""Import device parameters as candidates; never infer missing metric evidence."""
import hashlib
import json
from pathlib import Path

import numpy as np

from .g1_kinematics import transform


def intrinsic_parameters(raw):
    p = raw['intrinsic']
    if p['distortion_model'] != 'plumb bob':
        raise ValueError('Unsupported manufacturer distortion convention')
    matrix = [[p['fx'], 0., p['ppx']], [0., p['fy'], p['ppy']], [0., 0., 1.]]
    # OpenCV order is k1,k2,p1,p2,k3, not the JSON field ordering.
    coefficients = [p[k] for k in ('k1', 'k2', 'p1', 'p2', 'k3')]
    if not np.isfinite(matrix).all() or min(p['fx'], p['fy']) <= 0 or not np.isfinite(coefficients).all():
        raise ValueError('Nonfinite or invalid camera intrinsics')
    return {'matrix': matrix, 'distortion': coefficients, 'distortion_model': 'brown_conrady'}


def manufacturer_candidates(directory, stream_dimensions):
    """Preserve source hashes and unannotated transforms, including their ambiguity."""
    root = Path(directory)
    files = {}

    def read(name):
        raw = (root/name).read_bytes()
        files[name] = {'sha256': hashlib.sha256(raw).hexdigest(), 'path': str((root/name).resolve())}
        return json.loads(raw)

    devices = read('rs_camera_info.json')
    serials = {d['name']: str(d['SN']) for d in devices.values()}
    result = {'schema': 'g1_rgbd_manufacturer_candidates_v1', 'status': 'unverified',
              'usable_for_motion': False, 'cameras': {}, 'source_files': files}
    for name, dimensions in stream_dimensions.items():
        if name not in ('head', 'hand_left', 'hand_right') or len(dimensions) != 2:
            raise ValueError('Unknown camera or missing observed native dimensions')
        width, height = dimensions
        if any(type(x) is not int or x <= 0 for x in dimensions):
            raise ValueError('Invalid stream dimensions')
        intrinsics = intrinsic_parameters(read(name+'_intrinsic_params.json'))
        e = read(name+'_extrinsic_params.json')['extrinsic']
        t = np.eye(4)
        t[:3, :3], t[:3, 3] = e['rotation_matrix'], e['translation_vector']
        transform(t)  # Reject invalid rotations; does not identify their frame.
        result['cameras'][name] = {
            'serial': serials.get(name), 'native_width': width, 'native_height': height,
            'intrinsics': intrinsics, 'manufacturer_extrinsic_unresolved': t.tolist(),
            'extrinsic_direction': None, 'mount_link': None, 'depth_scale_m': None,
            'depth_pixel_frame': None, 'validated_for_device': False,
            'rgb_depth_registered': False, 'tool_calibration': None,
            'missing_evidence': ['active_sensor_depth_scale', 'published_depth_pixel_frame',
                                 'active_profile_identity', 'mount_frame_and_transform_direction',
                                 'independent_hand_eye_validation', 'tool_contact_calibration'],
        }
    return result


def sensor_candidate(export, name, *, expected_serial, expected_dimensions):
    """Check sensor identity before returning factory geometry for further validation."""
    if export.get('schema') != 'g1_realsense_sensor_export_v1':
        raise ValueError('Unknown sensor export schema')
    if any(e.get('camera') == name for e in export.get('errors', [])):
        raise ValueError('Sensor read failed for '+name)
    row = export['cameras'][name]
    if row['serial'] != expected_serial:
        raise ValueError('Sensor serial does not match this wrist')
    scale = row['depth_scale_m']
    if row.get('depth_scale_source') != 'device.depth_sensor.get_depth_scale' or not np.isfinite(scale) or not 0 < scale < .01:
        raise ValueError('Depth scale must come from the sensor')
    for stream in ('color', 'depth'):
        p = row[stream]
        if (p['width'], p['height']) != tuple(expected_dimensions):
            raise ValueError('Native profile dimensions do not match the observed stream')
        k = np.asarray(p['matrix'], float)
        if k.shape != (3, 3) or not np.isfinite(k).all() or min(k[0, 0], k[1, 1]) <= 0 or not np.allclose(k[2], [0, 0, 1]):
            raise ValueError('Invalid factory camera matrix')
    transform(row['color_from_depth']['target_from_source'])
    return {**row, 'status': 'sensor_parameters_only', 'usable_for_motion': False,
            'validated_for_device': False, 'publication_association_verified': False,
            'rgb_depth_registered': False, 'camera_to_robot_verified': False}


def main():
    import argparse
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--manufacturer-dir', required=True, type=Path)
    p.add_argument('--capture-report', required=True, type=Path,
                   help='Native capture_result.json containing all three RGB profiles')
    p.add_argument('--output', required=True, type=Path)
    args = p.parse_args()
    if args.output.exists():
        p.error('Choose a new output file; calibration evidence is not overwritten')
    raw = args.capture_report.read_bytes()
    capture = json.loads(raw)
    dimensions = {}
    for name in ('head', 'hand_left', 'hand_right'):
        row = capture['streams'][name]
        if not row.get('received'):
            raise ValueError('No observed RGB stream for '+name)
        dimensions[name] = (row['width'], row['height'])
    result = manufacturer_candidates(args.manufacturer_dir, dimensions)
    result['capture_report_sha256'] = hashlib.sha256(raw).hexdigest()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('x') as f:
        json.dump(result, f, indent=2, allow_nan=False)
        f.write('\n')
    print(json.dumps({'output': str(args.output), 'status': result['status'],
                      'usable_for_motion': False, 'cameras': list(result['cameras'])}))


if __name__ == '__main__':
    main()
