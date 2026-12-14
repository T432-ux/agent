"""Measured marker surface geometry and bounded alignment error.

Raw-depth inspection is useful before calibration, but never upgrades array
coordinates or assumed depth units into hardware targets. No robot commands.
"""
import numpy as np
from PIL import Image
from scipy import ndimage

from .g1_kinematics import transform
from .g1_surface import calibrated_camera, fit_current_table, points_from_depth, principal_axes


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
    center, axes = principal_axes(points)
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
