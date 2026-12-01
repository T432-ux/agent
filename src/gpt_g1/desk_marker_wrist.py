"""Relative wrist observation for the wrapped-marker trial.

Uses verified RGB/depth stream units and an empirical successful grasp image.
Factory mount rotation supplies only bounded correction proposals; this does
not promote pending absolute camera/TCP calibration to verified geometry.
"""
from pathlib import Path
import json
import cv2
import numpy as np
from scipy import ndimage

from .g1_perception import CameraGeometry, deproject_depth_pixels, normalized_camera_points

ROOT = Path(__file__).resolve().parents[2]
PROFILE = ROOT/'assets/g1/calibration_20261105_factory_reuse/hand_left.json'
REFERENCE_IMAGE = ROOT/'data/20261105_102135_subtask_01_marker_566a93/execution/held.json'
# Reviewed centerline of the actually retained marker, away from the fingers.
REFERENCE_LINE_UV = np.array([[473., 125.], [447., 395.]])


def local_contrast(rgb, *, rows=375):
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    # Retain the exact 91-pixel statistic around the reviewed shaft region.
    # Avoid filtering the whole image twice on every control observation.
    crop = gray[:rows, 285:590]
    # Same rank and symmetric edge convention as ndimage's 75th percentile,
    # using contiguous partition work instead of per-pixel generic filtering.
    windows=np.lib.stride_tricks.sliding_window_view(
        np.pad(crop,((0,0),(45,45)),mode='symmetric'),91,axis=1)
    background=np.partition(windows,68,axis=-1)[:,:,68]
    result = np.zeros(gray.shape, dtype=float)
    result[:rows, 285:590] = background.astype(float)-crop
    return result


def marker_line(rgb, *, contrast=None):
    if rgb.shape != (480, 848, 3):
        raise ValueError('Unexpected wrist stream geometry')
    contrast = local_contrast(rgb) if contrast is None else contrast
    mask = contrast > 22
    mask[:, :330] = False; mask[:, 545:] = False; mask[210:] = False
    mask = ndimage.binary_closing(mask, structure=np.ones((13, 3)))
    labels, count = ndimage.label(mask)
    candidates = []
    for label in range(1, count+1):
        yy, xx = np.nonzero(labels == label)
        if len(xx) < 600 or np.ptp(yy) < 65 or np.ptp(xx) > 130:
            continue
        rows, centers = [], []
        for y in range(int(yy.min()), int(yy.max())+1):
            x = xx[yy == y]
            if 12 <= len(x) <= 85:
                rows.append(y); centers.append(float(np.median(x)))
        if len(rows) < 55:
            continue
        a, b = np.polyfit(rows, centers, 1)
        residual = float(np.median(np.abs(np.array(centers)-(a*np.array(rows)+b))))
        if abs(a) > .35 or residual > 5:
            continue
        candidates.append({'line_u_av_b': [float(a), float(b)], 'top_v': int(yy.min()),
            'bottom_v': int(yy.max()), 'residual_px': residual, 'support_rows': len(rows)})
    if len(candidates) != 1:
        raise ValueError(f'Wrist view has {len(candidates)} unambiguous marker axes')
    return candidates[0]


def observe_marker(packet, *, profile=None, with_endpoint=True):
    profile = profile or json.loads(PROFILE.read_text())
    if packet.get('camera') != 'hand_left' or packet.get('source_pair_verified') is not True:
        raise ValueError('Fresh paired left wrist RGB-D required')
    stream = packet.get('stream_geometry', {})
    if (stream.get('depth_scale_verified') is not True or stream.get('rgb_depth_registered') is not True
            or stream.get('sensor_serial') != profile['device_binding']['sensor_serial']):
        raise ValueError('Wrist depth units/registration/device binding unavailable')
    rgb = cv2.cvtColor(cv2.imread(packet['rgb_artifact']), cv2.COLOR_BGR2RGB)
    depth = np.load(packet['depth_artifact'], allow_pickle=False)
    camera = CameraGeometry(**profile['camera_geometry'])
    if depth.shape != rgb.shape[:2] or depth.dtype != np.dtype('<u2'):
        raise ValueError('Unexpected wrist depth array')
    contrast = local_contrast(rgb, rows=375 if with_endpoint else 210)
    line = marker_line(rgb, contrast=contrast); a, b = line['line_u_av_b']
    y = np.arange(line['top_v']+8, line['bottom_v']-7)
    uv = np.array([[round(a*v+b)+dx, v] for v in y for dx in range(-3, 4)], int)
    z = depth[uv[:, 1], uv[:, 0]]*camera.depth_scale_m
    good = (z > .06) & (z < .65)
    if good.sum() < 80 or good.mean() < .6:
        raise ValueError('Insufficient current wrist marker depth')
    points = deproject_depth_pixels(uv[good], z[good], camera)
    for _ in range(3):
        center = np.median(points, axis=0)
        _, _, axes = np.linalg.svd(points-center, full_matrices=False)
        axis = axes[0]; axis *= 1 if axis[1] >= 0 else -1
        transverse = np.linalg.norm(np.cross(points-center, axis), axis=1)
        points = points[transverse < .005]
        if len(points) < 70:
            raise ValueError('Wrist marker depth is not a consistent slender surface')
    extent = np.quantile((points-center)@axis, [.02, .98])
    extended_rows = 0
    if extent[1]-extent[0] < .035:
        # At close range the fixed upper detection band can contain less than
        # 35 mm although the shaft continues visibly between the fingers.
        # Extend only along the already measured 3-D shaft, retaining the
        # original length requirement and rejecting finger/background depth.
        more=[]
        previous_z=float(np.median(z[good][-35:]))
        for v in range(line['bottom_v']+1, min(line['bottom_v']+91, 300)):
            u=round(a*v+b)
            if not 380<=u<=520:break
            pixels=np.array([[u+dx,v] for dx in range(-3,4)],int)
            values=depth[pixels[:,1],pixels[:,0]]*camera.depth_scale_m
            # Closed fingers darken the background, so contrast alone hides
            # a still-visible dark shaft. Require dark pixels plus continuous
            # measured depth, then refit and check the complete 3-D segment.
            dark=(rgb[v,u-3:u+4].mean(axis=1)<110)
            supported=(values>.06)&(values<.65)&((contrast[v,u-3:u+4]>22)|dark)
            if supported.sum()<5:break
            current_z=float(np.median(values[supported]))
            if abs(current_z-previous_z)>.003:break
            extra=deproject_depth_pixels(pixels[supported],values[supported],camera)
            more.extend(extra);extended_rows+=1;previous_z=current_z
        if more:
            original=points.copy();candidate=np.vstack([points,more]);count=len(candidate)
            for _ in range(3):
                center=np.median(candidate,axis=0)
                _,_,axes=np.linalg.svd(candidate-center,full_matrices=False)
                axis=axes[0];axis*=1 if axis[1]>=0 else -1
                candidate=candidate[np.linalg.norm(np.cross(candidate-center,axis),axis=1)<.005]
            if (len(candidate)<.75*count or
                    np.median(np.linalg.norm(np.cross(original-center,axis),axis=1))>.005):
                raise ValueError('Extended marker depth disagrees with the original shaft')
            points=candidate
            extent=np.quantile((points-center)@axis,[.02,.98])
    if extent[1]-extent[0] < .035:
        raise ValueError('Too little marker visible for relative correction')
    # A visible upper endpoint identifies the midpoint. A clipped marker uses
    # the known same-object length only as a diagnostic; it is not a TCP fit.
    upper_clipped = line['top_v'] <= 12
    object_center = center.copy()
    center_source = 'partial_line_only'
    if not upper_clipped and with_endpoint:
        object_center = center+(extent[0]+.065)*axis
        center_source = 'visible_upper_endpoint_and_same_object_length'
    elif with_endpoint:
        last=line['bottom_v'];missing=0
        for v in range(line['bottom_v']+1,375):
            u=round(a*v+b)
            if not 10<=u<838:break
            dark=np.count_nonzero(contrast[v,u-5:u+6]>18)>=5
            if dark:last=v;missing=0
            else:missing+=1
            if missing>=8:break
        if missing>=8 and last<355:
            u,v=round(a*(last-3)+b),last-3
            window=depth[v-2:v+3,u-2:u+3];values=window[window>0]
            if len(values)>=15:
                end=deproject_depth_pixels([[u,v]],[float(np.median(values))*camera.depth_scale_m],camera)[0]
                if np.linalg.norm(np.cross(end-center,axis))<.006:
                    object_center=end-.063*axis
                    center_source='visible_lower_endpoint_and_same_object_length'
    return {'line': line, 'point_camera_m': center.tolist(), 'axis_camera': axis.tolist(),
        'object_center_camera_candidate_m': object_center.tolist(),
        'complete_upper_endpoint_visible': not upper_clipped,
        'center_source':center_source,
        'depth_support': len(points), 'depth_valid_fraction': float(good.mean()),
        'measured_shaft_extent_m':float(extent[1]-extent[0]), 'extended_shaft_rows':extended_rows,
        'depth_transverse_residual_m': float(np.median(np.linalg.norm(np.cross(points-center, axis), axis=1))),
        'captured_monotonic_s': packet['captured_monotonic_s'],
        'frame_identity': packet['rgb']['packet_identity'],
        'absolute_camera_tcp_accuracy_verified': False}


def correction_to_grasp_line(observation, base_from_wrist, descent_m, *, profile=None):
    if not .0 <= descent_m <= .12:
        raise ValueError('Unexpected predicted descent')
    profile = profile or json.loads(PROFILE.read_text())
    camera = CameraGeometry(**profile['camera_geometry'])
    rays = np.c_[normalized_camera_points(REFERENCE_LINE_UV, camera), np.ones(2)]
    normal = np.cross(*rays); normal /= np.linalg.norm(normal)
    rotation = np.asarray(base_from_wrist)[:3, :3]@np.array(profile['link_from_camera'])[:3, :3]
    point = np.array(observation['point_camera_m'])+rotation.T@np.array([0., 0., descent_m])
    axis = np.array(observation['axis_camera'])
    # Compare at the reference contact-image band; do not drive toward the
    # longitudinal midpoint. A large axis disagreement requires replanning.
    if abs(normal@axis) > .08:
        raise ValueError('Marker axis changed; replan grasp orientation')
    error = float(normal@point)
    gradient = normal@rotation.T[:, :2]
    scale = float(np.linalg.norm(gradient))
    if scale < .6:
        raise ValueError('Relative wrist correction is ill-conditioned')
    delta = np.r_[gradient*error/(scale*scale), 0.]
    distance = float(np.linalg.norm(delta))
    if distance > .03:
        raise ValueError('Marker is outside the local alignment region')
    if distance > .005:
        delta *= .005/distance
    return {'cross_axis_error_m': distance, 'proposed_delta_xyz_m': delta.tolist(),
        'grasp_region': 'shaft interval; no longitudinal centering command',
        'reference_image': str(REFERENCE_IMAGE), 'absolute_metric_accuracy_accepted': False}


def retained_between(before, after, *, profile=None):
    """Track the marker, not the stationary gripper, across a proof lift."""
    if before['rgb']['packet_identity'] == after['rgb']['packet_identity']:
        raise ValueError('Holding verification requires a new camera frame')
    profile = profile or json.loads(PROFILE.read_text())
    camera = CameraGeometry(**profile['camera_geometry'])
    a = cv2.imread(before['rgb_artifact']); b = cv2.imread(after['rgb_artifact'])
    ga, gb = [cv2.cvtColor(im, cv2.COLOR_BGR2GRAY) for im in (a, b)]
    line = marker_line(cv2.cvtColor(a, cv2.COLOR_BGR2RGB)); slope, intercept = line['line_u_av_b']
    mask = np.zeros(ga.shape, np.uint8)
    for y in range(line['top_v']+10, min(line['bottom_v']-5, 205)):
        x = round(slope*y+intercept); mask[y, x-9:x+10] = 255
    p = cv2.goodFeaturesToTrack(ga, maxCorners=80, qualityLevel=.015, minDistance=3, mask=mask)
    if p is None or len(p) < 8:
        raise ValueError('Insufficient marker texture for holding verification')
    q, ok, _ = cv2.calcOpticalFlowPyrLK(ga, gb, p, None, winSize=(21,21), maxLevel=3)
    back, reverse_ok, _ = cv2.calcOpticalFlowPyrLK(gb, ga, q, None, winSize=(21,21), maxLevel=3)
    p, q = p[:,0], q[:,0]
    good = ok[:,0].astype(bool) & reverse_ok[:,0].astype(bool) & (np.linalg.norm(back[:,0]-p,axis=1)<.8)
    p,q=p[good],q[good]
    if len(p)<8:
        raise ValueError('Marker feature tracks are ambiguous')
    dp,dq=[np.load(v['depth_artifact'],allow_pickle=False) for v in (before,after)]
    def depths(uv,d):
        result=[]
        for u,v in uv:
            x,y=round(float(u)),round(float(v))
            if not 2<=x<846 or not 2<=y<478:result.append(np.nan);continue
            w=d[y-1:y+2,x-1:x+2];w=w[w>0]
            result.append(float(np.median(w))*camera.depth_scale_m if len(w)>=5 else np.nan)
        return np.array(result)
    zp,zq=depths(p,dp),depths(q,dq);good=np.isfinite(zp)&np.isfinite(zq)
    if good.sum()<8:
        raise ValueError('Marker tracks lack paired depth')
    ca=deproject_depth_pixels(p[good],zp[good],camera);cb=deproject_depth_pixels(q[good],zq[good],camera)
    movement=float(np.median(np.linalg.norm(cb-ca,axis=1)))
    pixels=float(np.median(np.linalg.norm(q[good]-p[good],axis=1)))
    return {'retained':movement<=.0045 and pixels<=8., 'tracked_points':int(good.sum()),
        'median_camera_motion_m':movement,'median_image_motion_px':pixels,
        'method':'marker_RGBD_feature_tracks_across_checked_proof_lift'}
