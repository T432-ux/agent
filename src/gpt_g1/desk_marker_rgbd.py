"""Measured marker surface geometry and bounded alignment error.

Raw-depth inspection is useful before calibration, but never upgrades array
coordinates or assumed depth units into hardware targets. No robot commands.
"""
from dataclasses import replace
import numpy as np
from PIL import Image
from scipy import ndimage

from .g1_kinematics import transform
from .g1_perception import CameraGeometry, deproject_depth_pixels


def inspect_marker_rgbd(packet, roi):
    """Keep native depth; resize only the RGB detection mask with nearest pixels."""
    from .desk_marker_scene import locate_scene_marker
    rgb = Image.open(packet['rgb_artifact']).convert('RGB')
    depth = np.load(packet['depth_artifact'], allow_pickle=False)
    if packet['camera'] != 'head' or rgb.size != (1280, 800):
        raise ValueError('Head marker detector requires the current native 1280x800 profile')
    if depth.shape != (rgb.height, rgb.width) or depth.dtype != np.dtype('<u2'):
        raise ValueError('Native RGB/depth shapes or Z16 dtype disagree')
    if packet.get('source_pair_verified') is not True:
        raise ValueError('A source-matched RGB/depth pair is required')
    # Match the existing head preview without resampling the depth values.
    view = rgb.copy(); view.thumbnail((960, 720))
    marker, detected = locate_scene_marker(np.asarray(view), roi, with_mask=True)
    interior = ndimage.binary_erosion(detected, iterations=2)
    mask = np.asarray(Image.fromarray(interior).resize(rgb.size, Image.Resampling.NEAREST), bool)
    valid = mask & (depth > 0)
    y, x = np.nonzero(mask)
    if not len(x):
        raise ValueError('Marker interior is empty')
    center, axis = np.asarray(marker['center_uv']), np.asarray(marker['axis_uv'])
    along = (np.c_[x, y]*.75-center)@axis
    lo, hi = np.quantile(along, [.01, .99])
    bins = np.clip(((along-lo)/max(hi-lo, 1)*10).astype(int), 0, 9)
    observed = depth[y, x] > 0
    coverage = sum(np.count_nonzero(observed & (bins == i)) >= 3 for i in range(10))/10
    values = depth[valid]
    quality = {'marker': marker, 'native_mask_pixels': int(mask.sum()),
               'valid_depth_pixels': int(valid.sum()), 'valid_fraction': float(valid.sum()/mask.sum()),
               'longitudinal_coverage': coverage,
               'raw_percentiles': np.percentile(values, [10, 50, 90]).tolist() if len(values) else [],
               'depth_units': 'raw_z16', 'source_pair_verified': True,
               'spatial_registration_verified': packet.get('rgb_depth_registered') is True,
               'note': 'Same-array-index diagnostics until the stream calibration is verified',
               'metric_position_available': False}
    return quality, mask, depth, np.asarray(rgb)


def calibrated_camera(profile, *, kinematics=None, state=None):
    """A deployment bundle must explicitly bind scale, registration and camera pose."""
    if not profile:
        raise ValueError('RGB-D calibration missing: depth scale, registration and camera-to-robot transform required')
    evidence = profile.get('verification', {})
    for key in ('depth_scale', 'rgb_depth_registration', 'camera_to_robot'):
        if not isinstance(evidence.get(key), str) or not evidence[key].strip():
            raise ValueError('Missing RGB-D calibration evidence: '+key)
    camera = CameraGeometry(**profile['camera_geometry'])
    camera.validate()
    if camera.validated_for_device is not True or camera.rgb_depth_registered is not True:
        raise ValueError('RGB-D calibration is not validated for this device and stream')
    if profile.get('mount_link'):
        if state is None or kinematics is None:
            raise ValueError('Mounted camera requires the current robot state')
        positions = kinematics.positions_from_state(state)
        frames = kinematics.forward(positions)
        pose = frames[profile['mount_link']]@transform(profile['link_from_camera'])
        camera = replace(camera, base_from_camera=pose.tolist())
    elif profile.get('fixed_external_camera') is not True:
        raise ValueError('Specify the camera mount; a saved transform is not a live camera pose')
    return camera


def points_from_depth(depth, mask, camera):
    y, x = np.nonzero(mask & (depth > 0))
    z = depth[y, x].astype(float)*camera.depth_scale_m
    good = np.isfinite(z) & (z > .03) & (z < 3)
    x, y, z = x[good], y[good], z[good]
    if not len(z):
        return np.empty((0, 3), dtype=float)
    points = deproject_depth_pixels(np.c_[x, y], z, camera)
    t = transform(camera.base_from_camera)
    return points@t[:3, :3].T+t[:3, 3]


def fit_current_table(points):
    """RANSAC from this frame's surrounding surface; never fill object depth holes."""
    if len(points) < 80:
        raise ValueError('Too few current table depth samples')
    rng = np.random.default_rng(0)
    sample = points[rng.choice(len(points), min(2500, len(points)), replace=False)]
    best = None
    for _ in range(100):
        three = sample[rng.choice(len(sample), 3, replace=False)]
        normal = np.cross(three[1]-three[0], three[2]-three[0])
        length = np.linalg.norm(normal)
        if length < 1e-8 or abs(normal[2]/length) < .9:
            continue
        normal /= length
        inliers = np.abs((sample-three[0])@normal) < .004
        if best is None or inliers.sum() > best.sum():
            best = inliers
    if best is None or np.mean(best) < .65:
        raise ValueError('Current table plane is ambiguous')
    p = sample[best]
    # A narrow bright strip can fit a plane with tiny residual while leaving
    # its tilt essentially unconstrained. Require actual two-axis support.
    spread = np.linalg.eigvalsh(np.cov(p[:, :2].T))
    if spread[0] < .000025 or spread[-1]/spread[0] > 100:
        raise ValueError('Current table samples lack two-dimensional support')
    plane = np.linalg.lstsq(np.c_[p[:, :2], np.ones(len(p))], p[:, 2], rcond=None)[0]
    if np.linalg.norm(plane[:2]) > .5:
        raise ValueError('Current table plane tilt is inconsistent')
    residual = np.abs(p[:, 2]-np.c_[p[:, :2], np.ones(len(p))]@plane)
    return plane, {'samples': len(p), 'inlier_fraction': float(np.mean(best)),
                   'median_residual_m': float(np.median(residual)),
                   'xy_spread_eigenvalues_m2': spread.tolist()}


def current_table_mask(mask, rgb):
    """Select locally bright neutral surroundings despite exposure changes."""
    ring = ndimage.binary_dilation(mask, iterations=35) & ~ndimage.binary_dilation(mask, iterations=8)
    brightness = rgb.astype(float).mean(axis=2)
    if not np.any(ring):
        raise ValueError('No surrounding pixels for current table estimation')
    threshold = max(100., min(170., float(np.quantile(brightness[ring], .4))))
    chroma = rgb.max(axis=2).astype(float)-rgb.min(axis=2)
    return ring & (brightness >= threshold) & (chroma < 70)


def measure_marker_rgbd(packet, roi, profile, *, now_s, kinematics=None, state=None, inspection=None):
    camera = calibrated_camera(profile, kinematics=kinematics, state=state)
    if not 0 <= now_s-packet['captured_monotonic_s'] <= .35:
        raise ValueError('RGB-D observation expired before localization')
    quality, mask, depth, rgb = inspection if inspection is not None else inspect_marker_rgbd(packet, roi)
    if (camera.width, camera.height) != (depth.shape[1], depth.shape[0]):
        raise ValueError('Calibration does not match the native stream dimensions')
    if quality['valid_fraction'] < .4 or quality['longitudinal_coverage'] < .8 or quality['valid_depth_pixels'] < 80:
        raise ValueError('Insufficient object depth coverage; require another observation or camera')
    points = points_from_depth(depth, mask, camera)
    if len(points) < 80:
        raise ValueError('Insufficient metric object depth')
    center = np.median(points, axis=0)
    _, _, axes = np.linalg.svd(points-center, full_matrices=False)
    axis = axes[0]
    along = (points-center)@axis
    low, high = np.quantile(along, [.02, .98])
    center += (low+high)/2*axis
    transverse = np.linalg.norm((points-center)-np.outer((points-center)@axis, axis), axis=1)
    keep = transverse < .02
    if np.mean(keep) < .8 or not .07 <= high-low <= .20:
        raise ValueError('Measured marker surface is inconsistent with the object shape')
    ring = current_table_mask(mask, rgb)
    plane, table_quality = fit_current_table(points_from_depth(depth, ring, camera))
    quality.update(metric_position_available=True, spatial_registration_verified=True,
                   depth_scale_m=camera.depth_scale_m, calibration_id=camera.calibration_id,
                   observed_surface_center_m=center.tolist(), object_axis_m=axis.tolist(),
                   observed_length_m=float(high-low), table_plane_z_ax_by_c=plane.tolist(),
                   table_quality=table_quality, frame='base_link',
                   captured_monotonic_s=packet['captured_monotonic_s'],
                   source='current_rgbd', uses_archived_table_plane=False,
                   note='Observed surface geometry; contact offset and tool calibration are separate')
    return quality


def bounded_alignment_error(surface, wrist_pose, link_to_contact, surface_to_contact_m,
                            *, now_s, maximum_step_m=.005):
    """Return a correction proposal; the checked motion executor remains the owner."""
    if surface.get('metric_position_available') is not True or surface.get('source') != 'current_rgbd':
        raise ValueError('Alignment requires current measured metric geometry')
    if not 0 <= now_s-surface['captured_monotonic_s'] <= .35:
        raise ValueError('Alignment observation is stale')
    if not 0 < maximum_step_m <= .01:
        raise ValueError('Alignment step must be within 10 mm')
    offset = np.asarray(surface_to_contact_m, float)
    if offset.shape != (3,) or not np.isfinite(offset).all():
        raise ValueError('Measured surface-to-contact offset required')
    center = np.asarray(surface['observed_surface_center_m'], float)
    if center.shape != (3,) or not np.isfinite(center).all():
        raise ValueError('Measured object center must contain three finite coordinates')
    target = center+offset
    actual = (transform(wrist_pose)@transform(link_to_contact))[:3, 3]
    error = target-actual
    # XY alignment only. Descent requires its own current clearance check.
    step = np.r_[error[:2], 0.]
    norm = np.linalg.norm(step)
    if norm > maximum_step_m:
        step *= maximum_step_m/norm
    return {'position_error_m': error.tolist(), 'horizontal_error_m': float(np.linalg.norm(error[:2])),
            'proposed_delta_xyz_m': step.tolist(), 'motion_executed': False,
            'requires_checked_trajectory': True}
