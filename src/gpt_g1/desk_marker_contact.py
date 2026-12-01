"""Bounded relative height proposals from visible pad, shaft and table depth.

This is a same-gripper experimental observation, not a calibrated TCP. Camera
translation cancels in these relative distances. The factory rotation remains
a proposal source; the existing joint, torso and table path checks still apply.
"""
import cv2
import numpy as np

from .g1_perception import CameraGeometry, deproject_depth_pixels
from .desk_marker_rgbd import fit_current_table


def checked_arrays(packet, profile):
    stream = packet.get('stream_geometry', {})
    if (packet.get('camera') != 'hand_left' or packet.get('source_pair_verified') is not True
            or stream.get('depth_scale_verified') is not True
            or stream.get('rgb_depth_registered') is not True
            or stream.get('sensor_serial') != profile['device_binding']['sensor_serial']):
        raise ValueError('Relative contact measurement requires the bound paired wrist stream')
    image = cv2.imread(packet['rgb_artifact'])
    depth = np.load(packet['depth_artifact'], allow_pickle=False)
    if image is None or image.shape != (480, 848, 3) or depth.shape != (480, 848) or depth.dtype != np.dtype('<u2'):
        raise ValueError('Unexpected contact observation arrays')
    camera = CameraGeometry(**profile['camera_geometry'])
    return image, depth, camera


def measure_closed_pad(packets, profile, *, empty_raw_samples):
    """Measure a reviewed visible pad patch in five distinct empty-close frames."""
    if len(packets) != 5 or len(empty_raw_samples) != 5 or not all(119.7 <= raw <= 120.5 for raw in empty_raw_samples):
        raise ValueError('Pad reference requires five verified empty-close samples')
    identities = [tuple(p['rgb']['packet_identity']) for p in packets]
    if len(set(identities)) != 5:
        raise ValueError('Pad reference requires distinct camera frames')
    points = []
    for packet in packets:
        image, depth, camera = checked_arrays(packet, profile)
        patch = depth[257:264, 447:454]*camera.depth_scale_m
        good = (patch > .11) & (patch < .14) & (image[257:264, 447:454].mean(2) < 100)
        if good.sum() < 30:
            raise ValueError('Visible pad has insufficient depth support')
        z = float(np.median(patch[good]))
        if np.median(abs(patch[good]-z)) > .0015:
            raise ValueError('Visible pad depth is ambiguous')
        points.append(deproject_depth_pixels([[450, 260]], [z], camera)[0])
    if np.max(np.ptp(points, axis=0)) > .002:
        raise ValueError('Visible pad depth is unstable across frames')
    return {'point_camera_m': np.median(points, axis=0).tolist(),
            'frame_identities': identities, 'spread_m': np.ptp(points, axis=0).tolist(),
            'sensor_serial': profile['device_binding']['sensor_serial'],
            'reference_kind': 'visible_empty_gripper_pad_surface',
            'tcp_calibration_verified': False}


def relative_height_proposal(row, nominal_target_z, reference, profile, *, now_s):
    packet = row['packet']
    if not 0 <= now_s-packet['captured_monotonic_s'] <= .35:
        raise ValueError('Relative height observation expired')
    if reference['sensor_serial'] != profile['device_binding']['sensor_serial']:
        raise ValueError('Pad reference belongs to a different camera')
    image, depth, camera = checked_arrays(packet, profile)
    pose = np.array(row['pose']); rotation = pose[:3, :3]@np.array(profile['link_from_camera'])[:3, :3]
    geometry = row['geometry']; slope, intercept = geometry['line']['line_u_av_b']
    y, x = np.indices(depth.shape); side_distance = abs(x-slope*y-intercept)
    mask = ((y > 15) & (y < 200) & (side_distance > 22) & (side_distance < 90)
            & (image.mean(2) > 120) & (np.ptp(image.astype(float), axis=2) < 55) & (depth > 0))
    v, u = np.nonzero(mask); uv = np.c_[u[::3], v[::3]]
    points = deproject_depth_pixels(uv, depth[uv[:, 1], uv[:, 0]]*camera.depth_scale_m, camera)@rotation.T
    plane, quality = fit_current_table(points)
    if quality['median_residual_m'] > .0015:
        raise ValueError('Relative table surface is too noisy')
    normal = np.r_[-plane[:2], 1.]; normal /= np.linalg.norm(normal)
    offset = plane[2]/np.linalg.norm(np.r_[-plane[:2], 1.])
    nominal_descent = float(pose[2, 3]-nominal_target_z)
    if not .003 <= nominal_descent <= .11:
        raise ValueError('Relative height requires a reviewed open-hand hover')
    point = np.array(geometry['point_camera_m'])@rotation.T
    axis = np.array(geometry['axis_camera'])@rotation.T
    if abs(axis[2]) > .12:
        raise ValueError('Marker axis is inconsistent with a tabletop grasp')
    pad = np.array(reference['point_camera_m'])@rotation.T
    # Match an available shaft interval in XY, never require its midpoint.
    along = float((pad[:2]-point[:2])@axis[:2]/(axis[:2]@axis[:2]))
    shaft = point+along*axis
    if np.linalg.norm(shaft[:2]-pad[:2]) > .03:
        raise ValueError('Marker is outside the pad height observation region')
    if geometry['center_source'] == 'partial_line_only':
        raise ValueError('A visible endpoint is required to check shaft overlap')
    center = np.array(geometry['object_center_camera_candidate_m'])@rotation.T
    if abs((shaft-center)@axis) > .050:
        raise ValueError('Proposed contact is too close to a marker endpoint')
    top_clearance = float(point@normal-offset)
    if not .008 <= top_clearance <= .030:
        raise ValueError('Measured marker surface is inconsistent with the support table')
    pad_gap = float(pad[2]-nominal_descent-shaft[2])
    extra = float(np.clip(.006-pad_gap, -.012, 0.))
    finger_clearances = []
    for x0, y0, x1, y1 in ((331, 213, 365, 282), (536, 253, 577, 335)):
        patch = depth[y0:y1, x0:x1]*camera.depth_scale_m
        good = (patch > .09) & (patch < .15) & (image[y0:y1, x0:x1].mean(2) < 100)
        if good.mean() < .25:
            raise ValueError('Open finger depth is not sufficiently visible')
        v, u = np.nonzero(good); uv = np.c_[u+x0, v+y0]
        cloud = deproject_depth_pixels(uv, patch[good], camera)@rotation.T
        clearance = float(np.quantile(cloud@normal-offset, .01)-nominal_descent*normal[2])
        finger_clearances.append(clearance)
    # Keep 8 mm visible finger/table margin plus 2 mm measurement allowance.
    # This extra gate does not replace the empirical path/table check.
    extra = max(extra, (.010-min(finger_clearances))/normal[2])
    if extra > .001 or pad_gap+extra > .010:
        raise ValueError('No supported grasp height with sufficient visible finger/table clearance')
    extra = min(0., extra)
    return {'target_z_m': float(nominal_target_z+extra), 'extra_descent_m': -extra,
            'nominal_pad_above_marker_m': pad_gap, 'proposed_pad_above_marker_m': pad_gap+extra,
            'visible_finger_table_clearance_m': [gap+extra*normal[2] for gap in finger_clearances],
            'marker_surface_table_clearance_m': top_clearance, 'table_quality': quality,
            'frame_identity': packet['rgb']['packet_identity'],
            'captured_monotonic_s': packet['captured_monotonic_s'],
            'absolute_camera_tcp_accuracy_verified': False}
