"""Object-independent metric surfaces for calibrated task adapters."""
from dataclasses import dataclass, replace

import numpy as np

from .agent_contracts import AgentError
from .g1_kinematics import transform
from .g1_perception import CameraGeometry, deproject_depth_pixels


MIN_SEPARATION_MM = 5


def metric_endpoints(rows, metric, axis):
    """Return unique low/high labels. Apply the same gap to each end before display rounding."""
    values = sorted((round(row[metric][axis]*1e6), row["label"]) for row in rows)
    gap = MIN_SEPARATION_MM * 1000
    return (values[0][1] if values[1][0]-values[0][0] >= gap else None,
            values[-1][1] if values[-1][0]-values[-2][0] >= gap else None)


@dataclass(frozen=True)
class ViewPose:
    """Read-only coordinate preview bound to the observation, never to a later query."""
    basis: str
    base_from_camera: np.ndarray | None = None
    receipt_span_s: float | None = None

    def preview(self, rows):
        if self.base_from_camera is None:
            return {'available': False, 'reason': self.basis, 'for_motion': False}
        rotation = self.base_from_camera[:3, :3]
        origin = self.base_from_camera[:3, 3]
        points = np.asarray([row['surface_median_m'] for row in rows]) @ rotation.T + origin
        surfaces = []
        for row, point in zip(rows, points):
            axis = row.get('long_axis_unit')
            surfaces.append({'label': row['label'], 'point_m': point.round(6).tolist(),
                             'long_axis_unit': None if axis is None else (rotation @ axis).round(6).tolist()})
        result = {'available': True, 'frame': 'base_link', 'basis': self.basis, 'for_motion': False,
                  'surfaces': surfaces}
        if self.receipt_span_s is not None:
            result['receipt_span_s'] = round(self.receipt_span_s, 6)
        if len(surfaces) >= 2:
            low, high = metric_endpoints(surfaces, 'point_m', 2)
            result['vertical_order'] = dict(axis='base_link.z', min_gap_mm=MIN_SEPARATION_MM,
                                            highest_surface=high, lowest_surface=low)
        if len(rows) == 2:
            result['delta_xyz_m'] = (points[1] - points[0]).round(6).tolist()
        return result


def capture_view_pose(profile, backend, receipts):
    """Capture a camera pose only when independent device and robot evidence is present."""
    if profile['camera_geometry'].get('validated_for_device') is not True:
        return ViewPose('unverified_camera_to_robot')
    binding = profile['device_binding']
    if not binding.get('urdf_sha256') or binding['urdf_sha256'] != backend.kinematics.model_id:
        return ViewPose('robot_model_mismatch')
    mounted = bool(profile.get('mount_link'))
    if mounted == (profile.get('fixed_external_camera') is True):
        return ViewPose('camera_pose_unknown')
    stamps = list(receipts)
    state = None
    try:
        if mounted:
            topics = ('arms', 'head', 'waist')
            state = backend.cache.snapshot(topics)
            for key in topics:
                row = state[key]
                if not row['source_stamp_ns'] or row['last_source_advance_s'] is None:
                    return ViewPose('missing_pose_stamp')
                stamps.extend((row['received_monotonic_s'], row['last_source_advance_s']))
        # This bound is on local arrival times. Exposure synchronization is not implied.
        span = max(stamps) - min(stamps)
        if not np.isfinite(stamps).all() or span > .05:
            return ViewPose('pose_time_mismatch')
        camera = calibrated_camera(profile, kinematics=backend.kinematics, state=state)
        matrix = transform(camera.base_from_camera).copy()
    except AgentError as exc:
        return ViewPose(exc.code)
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        return ViewPose('invalid_camera_pose')
    return ViewPose('mount_feedback' if mounted else 'fixed_camera', matrix, span)


def principal_axes(points):
    """Median and orthogonal axes of a visible surface, in the input frame."""
    points = np.asarray(points)
    if points.ndim != 2 or points.shape[1] != 3 or len(points) < 3 or not np.isfinite(points).all():
        raise ValueError('Expected at least three finite 3D surface points')
    center = np.median(points, axis=0)
    _, _, axes = np.linalg.svd(points-center, full_matrices=False)
    return center, axes


def principal_spans(points, center, axes):
    """P95 minus P5 along each principal axis, not full physical dimensions."""
    return np.ptp(np.percentile((points-center)@axes.T, [5, 95], axis=0), axis=0)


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
    rows, columns = np.nonzero(mask & (depth > 0))
    metric_depth = depth[rows, columns].astype(float)*camera.depth_scale_m
    good = np.isfinite(metric_depth) & (metric_depth > .03) & (metric_depth < 3)
    columns, rows, metric_depth = columns[good], rows[good], metric_depth[good]
    if not len(metric_depth):
        return np.empty((0, 3), dtype=float)
    points = deproject_depth_pixels(np.c_[columns, rows], metric_depth, camera)
    base_transform = transform(camera.base_from_camera)
    return points@base_transform[:3, :3].T+base_transform[:3, 3]


def fit_current_table(points):
    """Require current two-axis support: a thin strip cannot constrain plane tilt."""
    plane, quality, _ = _fit_front_plane(points)
    return plane, quality


def _fit_front_plane(points):
    """Fit z = ax + by + c in the input frame and retain the actual inliers."""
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
    support = sample[best]
    spread = np.linalg.eigvalsh(np.cov(support[:, :2].T))
    if spread[0] < .000025 or spread[-1]/spread[0] > 100:
        raise ValueError('Current table samples lack two-dimensional support')
    plane = np.linalg.lstsq(np.c_[support[:, :2], np.ones(len(support))], support[:, 2], rcond=None)[0]
    if np.linalg.norm(plane[:2]) > .5:
        raise ValueError('Current table plane tilt is inconsistent')
    residual = np.abs(support[:, 2]-np.c_[support[:, :2], np.ones(len(support))]@plane)
    return plane, {'samples': len(support), 'inlier_fraction': float(np.mean(best)),
                   'median_residual_m': float(np.median(residual)),
                   'xy_spread_eigenvalues_m2': spread.tolist()}, support


def optical_plane_offsets(points, surfaces):
    """Perpendicular distance toward the camera, restricted to the supported patch."""
    import cv2
    try:
        plane, quality, inliers = _fit_front_plane(points)
    except (ValueError, np.linalg.LinAlgError):
        return {'available': False, 'reason': 'insufficient_plane_support'}
    if plane[2] <= 0 or not np.isfinite(plane).all():
        return {'available': False, 'reason': 'invalid_plane'}
    # A positive signed distance lies on the camera side of the plane.
    normal = np.r_[plane[:2], -1.]
    length = np.linalg.norm(normal)
    normal /= length
    intercept = float(plane[2] / length)
    hull = cv2.convexHull(inliers[:, :2].astype(np.float32))
    offsets = []
    for row in surfaces:
        point = np.asarray(row['surface_median_m'])
        distance = float(normal @ point + intercept)
        foot = point - distance * normal
        if cv2.pointPolygonTest(hull, tuple(map(float, foot[:2])), False) < 0:
            return {'available': False, 'reason': 'outside_plane_support'}
        offsets.append({'label': row['label'], 'signed_distance_m': round(distance, 6)})
    return {'available': True, 'frame': 'color_optical', 'normal_toward_camera': normal.round(8).tolist(),
            'offset_m': round(intercept, 8), 'quality': quality, 'surfaces': offsets}
