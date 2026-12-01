"""Calibrated RGB-D geometry and explicit, independently sourced task evidence.

All calibration estimators produce candidates. Live physical applicability
requires independent validation data; SDK parameter files alone do not prove it.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import math

import numpy as np

from .agent_contracts import AgentError
from .g1_feedback import DetectorEvidence
from .g1_kinematics import transform


def rigid_calibration(source_points_m, target_points_m, *, heldout_source=None, heldout_target=None):
    source, target = np.asarray(source_points_m, float), np.asarray(target_points_m, float)
    if source.shape != target.shape or source.ndim != 2 or source.shape[1] != 3 or len(source) < 4 or not np.isfinite([source, target]).all():
        raise AgentError("invalid_calibration", "Provide at least four matched finite 3-D landmarks")
    a, b = source-source.mean(0), target-target.mean(0)
    if np.linalg.matrix_rank(a) < 2 or np.linalg.matrix_rank(b) < 2:
        raise AgentError("degenerate_calibration", "Landmarks are collinear")
    u, _, vt = np.linalg.svd(a.T @ b)
    rotation = vt.T @ u.T
    if np.linalg.det(rotation) < 0:
        vt[-1] *= -1
        rotation = vt.T @ u.T
    matrix = np.eye(4)
    matrix[:3, :3] = rotation
    matrix[:3, 3] = target.mean(0) - rotation @ source.mean(0)
    result = {"transform_target_from_source": matrix.tolist(), "status": "candidate",
              "training_rmse_m": float(np.sqrt(np.mean(np.sum((source @ rotation.T + matrix[:3, 3] - target)**2, axis=1)))),
              "hardware_verified": False, "heldout_rmse_m": None}
    if heldout_source is not None and heldout_target is not None:
        x, y = np.asarray(heldout_source, float), np.asarray(heldout_target, float)
        if x.shape != y.shape or x.ndim != 2 or x.shape[1] != 3 or len(x) < 3 or not np.isfinite([x, y]).all():
            raise AgentError("invalid_calibration", "At least three independent validation pairs required")
        result["heldout_rmse_m"] = float(np.sqrt(np.mean(np.sum((x @ rotation.T + matrix[:3, 3] - y)**2, axis=1))))
    elif heldout_source is not None or heldout_target is not None:
        raise AgentError("invalid_calibration", "Supply both held-out source and target points")
    return result


def pivot_tcp_calibration(base_from_link_poses):
    poses = [transform(p) for p in base_from_link_poses]
    if len(poses) < 6:
        raise AgentError("invalid_calibration", "Six or more varied orientations required for pivot calibration")
    a = np.concatenate([np.c_[p[:3, :3], -np.eye(3)] for p in poses])
    b = np.concatenate([-p[:3, 3] for p in poses])
    if np.linalg.matrix_rank(a) < 6 or np.linalg.cond(a) > 1e6:
        raise AgentError("degenerate_calibration", "TCP pivot orientations lack independent excitation")
    result, *_ = np.linalg.lstsq(a, b, rcond=None)
    return {"tcp_translation_in_link_m": result[:3].tolist(), "pivot_in_base_m": result[3:].tolist(),
            "residual_rms_m": float(np.sqrt(np.mean((a @ result-b)**2))),
            "tcp_orientation": "not_estimated_by_pivot_method", "status": "candidate", "hardware_verified": False}


@dataclass(frozen=True)
class CameraGeometry:
    width: int
    height: int
    matrix: tuple
    distortion: tuple
    base_from_camera: tuple
    depth_scale_m: float
    calibration_id: str
    validated_for_device: bool = False
    rgb_depth_registered: bool = False
    distortion_model: str = 'brown_conrady'
    depth_value_frame: str = 'color_optical'
    color_from_depth: tuple | None = None

    def validate(self):
        k = np.asarray(self.matrix, float)
        if k.shape != (3, 3) or not np.isfinite(k).all() or min(k[0, 0], k[1, 1]) <= 0 or not np.allclose(k[2], [0, 0, 1]):
            raise AgentError("invalid_intrinsics", "Invalid camera matrix")
        if not 0 < self.depth_scale_m <= 1 or not math.isfinite(self.depth_scale_m) or min(self.width, self.height) <= 0:
            raise AgentError("invalid_intrinsics", "Invalid dimensions/depth scale")
        transform(self.base_from_camera)
        distortion = np.asarray(self.distortion, float)
        if distortion.size not in (0, 4, 5, 8, 12, 14) or not np.isfinite(distortion).all() or not self.calibration_id:
            raise AgentError("invalid_intrinsics", "Unsupported distortion coefficients or missing calibration identity")
        if self.distortion_model not in ('none', 'brown_conrady', 'inverse_brown_conrady'):
            raise AgentError('invalid_intrinsics', 'Unsupported camera distortion model')
        if self.distortion_model == 'inverse_brown_conrady' and distortion.size != 5:
            raise AgentError('invalid_intrinsics', 'RealSense inverse Brown requires five coefficients')
        if self.distortion_model == 'none' and np.any(distortion != 0):
            raise AgentError('invalid_intrinsics', 'Undistorted geometry cannot contain nonzero distortion')
        if self.depth_value_frame not in ('color_optical', 'depth_optical'):
            raise AgentError('invalid_intrinsics', 'Unknown depth value coordinate frame')
        if self.depth_value_frame == 'depth_optical':
            if self.color_from_depth is None:
                raise AgentError('invalid_intrinsics', 'Aligned source-Z requires the color-from-depth transform')
            transform(self.color_from_depth)
        elif self.color_from_depth is not None:
            transform(self.color_from_depth)


def normalized_camera_points(pixels, camera: CameraGeometry):
    """Return camera rays with z=1 using the declared distortion convention.

    The inverse Brown branch follows librealsense 2.56.2's deprojection
    recurrence (rs2_deproject_pixel_to_point), including its ten iterations.
    Ordinary Brown/OpenCV profiles retain the existing OpenCV behavior.
    """
    camera.validate()
    pixels = np.asarray(pixels, float)
    if pixels.ndim != 2 or pixels.shape[1] != 2 or not np.isfinite(pixels).all():
        raise AgentError('invalid_pixels', 'Expected finite Nx2 pixel coordinates')
    if not len(pixels):
        return np.empty((0, 2))
    k, coefficients = np.asarray(camera.matrix, float), np.asarray(camera.distortion, float).ravel()
    if camera.distortion_model == 'brown_conrady':
        import cv2
        return cv2.undistortPoints(pixels.reshape(-1, 1, 2), k, coefficients).reshape(-1, 2)
    original = (pixels-k[:2, 2])/np.array([k[0, 0], k[1, 1]])
    if camera.distortion_model == 'none':
        return original
    x0, y0 = original.T
    x, y = x0.copy(), y0.copy()
    k1, k2, p1, p2, k3 = coefficients
    with np.errstate(over='ignore', invalid='ignore', divide='ignore'):
        for _ in range(10):
            radius2 = x*x+y*y
            radial = 1+((k3*radius2+k2)*radius2+k1)*radius2
            xq, yq = x*radial, y*radial
            dx = 2*p1*xq*yq+p2*(radius2+2*xq*xq)
            dy = 2*p2*xq*yq+p1*(radius2+2*yq*yq)
            x, y = (x0-dx)/radial, (y0-dy)/radial
    result = np.c_[x, y]
    if not np.isfinite(result).all():
        raise AgentError('invalid_intrinsics', 'Inverse Brown deprojection diverged')
    return result


def deproject_depth_pixels(pixels, depth_m, camera: CameraGeometry):
    """Unproject color pixels while preserving the publisher's Z convention.

    RealSense alignment transfers source depth Z to the color pixel grid.
    That value is not exactly color-camera Z when optical axes differ.
    Pixel rasterization and occlusion uncertainty remain after this conversion.
    """
    xy = normalized_camera_points(pixels, camera)
    z = np.asarray(depth_m, float)
    if z.shape != (len(xy),) or not np.isfinite(z).all() or np.any(z <= 0):
        raise AgentError('invalid_depth', 'Expected positive finite metric depth per pixel')
    rays = np.c_[xy, np.ones(len(xy))]
    if camera.depth_value_frame == 'depth_optical':
        t = transform(camera.color_from_depth)
        source_z_axis = t[:3, 2]
        divisor = rays @ source_z_axis
        if np.any(divisor <= 1e-6):
            raise AgentError('invalid_depth', 'Aligned depth ray is outside the source-camera field')
        z = (z + source_z_axis @ t[:3, 3]) / divisor
        if np.any(z <= 0) or not np.isfinite(z).all():
            raise AgentError('invalid_depth', 'Aligned source-Z cannot produce a positive color Z')
    return rays*z[:, None]


def localize_mask(depth, mask, camera: CameraGeometry, *, rgb_time_s, depth_time_s, now_s, max_pair_gap_s=.05):
    camera.validate()
    depth, mask = np.asarray(depth), np.asarray(mask, bool)
    if depth.shape != (camera.height, camera.width) or mask.shape != depth.shape:
        raise AgentError("image_mismatch", "Depth/mask dimensions disagree with calibration")
    if not camera.rgb_depth_registered:
        raise AgentError("unregistered_rgbd", "A color mask cannot index unregistered depth")
    if not 0 <= now_s - rgb_time_s <= .5 or not 0 <= now_s - depth_time_s <= .5 or abs(rgb_time_s-depth_time_s) > max_pair_gap_s:
        raise AgentError("stale_image", "RGB/depth timestamps are stale or unmatched")
    valid = mask & np.isfinite(depth) & (depth > 0)
    y, x = np.where(valid)
    if len(x) < 20:
        raise AgentError("insufficient_depth", "Too few valid masked depth pixels")
    z = depth[y, x].astype(float) * camera.depth_scale_m
    median = np.median(z)
    mad = float(np.median(np.abs(z-median)))
    keep = (np.abs(z-median) <= max(.01, 4*mad)) & (z > .03) & (z < 3)
    x, y, z = x[keep], y[keep], z[keep]
    if len(z) < 20:
        raise AgentError("insufficient_depth", "Depth outlier rejection left too few pixels")
    points = deproject_depth_pixels(np.c_[x, y], z, camera)
    t = transform(camera.base_from_camera)
    points = points @ t[:3, :3].T + t[:3, 3]
    return {"center_m": np.median(points, axis=0).tolist(),
            "observed_surface_bounds_m": [points.min(0).tolist(), points.max(0).tolist()],
            "depth_mad_m": mad, "sample_count": len(points), "frame": "base_link",
            "calibration_id": camera.calibration_id, "captured_monotonic_s": min(rgb_time_s, depth_time_s),
            "hardware_geometry_verified": camera.validated_for_device,
            "note": "Visible surface bounds are not the complete object or container interior"}


def green_regions(rgb):
    """Color candidates only: multiple green objects remain ambiguous."""
    import cv2
    image = np.asarray(rgb)
    if image.ndim != 3 or image.shape[2] != 3 or image.dtype != np.uint8:
        raise AgentError("invalid_image", "Expected uint8 RGB")
    hsv = cv2.cvtColor(image, cv2.COLOR_RGB2HSV)
    mask = cv2.inRange(hsv, np.array([35, 50, 35]), np.array([90, 255, 255]))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    return [{"bbox_xywh": stats[i, :4].tolist(), "area_pixels": int(stats[i, 4]), "mask": labels == i}
            for i in range(1, count) if stats[i, 4] >= 100]


@dataclass(frozen=True)
class ObjectTrack:
    object_id: str
    center_m: tuple
    bounds_m: tuple
    tcp_m: tuple
    gripper_closed: bool
    captured_s: float
    frame_sequence: int
    calibration_id: str
    source: str


class ResultDetectors:
    def __init__(self, store):
        self.store = store
        self.tracks = {}
        self._grasp_offsets = {}
        self._grasp_baselines = {}

    def add_track(self, track: ObjectTrack):
        from .g1_manipulation import bounds
        measured_bounds = bounds(track.bounds_m)
        if (len(track.center_m) != 3 or len(track.tcp_m) != 3
                or not np.isfinite([*track.center_m, *track.tcp_m, track.captured_s]).all()
                or np.any(track.center_m < measured_bounds[0]) or np.any(track.center_m > measured_bounds[1])
                or type(track.gripper_closed) is not bool or not track.source or not track.calibration_id):
            raise AgentError("invalid_track", "Nonfinite tracked geometry")
        rows = self.tracks.setdefault(track.object_id, deque(maxlen=100))
        if rows and (track.frame_sequence <= rows[-1].frame_sequence or track.captured_s <= rows[-1].captured_s):
            raise AgentError("repeated_image", "Object evidence must use advancing image frames")
        if rows and rows[-1].calibration_id != track.calibration_id:
            rows.clear()
            self._grasp_offsets.pop(track.object_id, None)
            self._grasp_baselines.pop(track.object_id, None)
        if not track.gripper_closed:
            self._grasp_offsets.pop(track.object_id, None)
            self._grasp_baselines.pop(track.object_id, None)
        elif rows and track.captured_s-rows[-1].captured_s > .5:
            self._grasp_offsets.pop(track.object_id, None)
            self._grasp_baselines.pop(track.object_id, None)
            rows.clear()
        if track.gripper_closed:
            self._grasp_baselines.setdefault(track.object_id, track)
        rows.append(track)

    def grasp(self, object_id, *, window_s=1.0, follow_tolerance_m=.01, required_lift_m=.02):
        rows = list(self.tracks.get(object_id, ()))
        now = self.store.clock()
        last_open = next((i for i in range(len(rows)-1, -1, -1) if not rows[i].gripper_closed), -1)
        rows = rows[last_open+1:]
        rows = [r for r in rows if 0 <= now-r.captured_s <= window_s and r.gripper_closed]
        value = None
        if len(rows) >= 3 and now-rows[-1].captured_s <= .5:
            relative = np.array([np.array(r.center_m)-r.tcp_m for r in rows])
            baseline = self._grasp_baselines.get(object_id, rows[0])
            lift = rows[-1].center_m[2]-baseline.center_m[2]
            tcp_lift = rows[-1].tcp_m[2]-baseline.tcp_m[2]
            previous = self._grasp_offsets.get(object_id)
            anchor_offset = np.array(baseline.center_m)-baseline.tcp_m
            follows = (np.max(np.linalg.norm(relative-relative.mean(0), axis=1)) <= follow_tolerance_m
                       and np.linalg.norm(relative[-1]-anchor_offset) <= follow_tolerance_m)
            value = bool(follows and ((lift >= required_lift_m and tcp_lift >= required_lift_m)
                                     or (previous is not None and np.linalg.norm(relative[-1]-previous) <= follow_tolerance_m)))
            if value:
                self._grasp_offsets[object_id] = relative[-1]
            else:
                self._grasp_offsets.pop(object_id, None)
                if not follows:
                    self._grasp_baselines[object_id] = rows[-1]
        if rows:
            latest = rows[-1]
            self.store.update(DetectorEvidence("grasp", value, object_id, None, latest.captured_s,
                                                latest.source + ":visual_following", latest.calibration_id))
        return value

    def support_from_force(self, object_id, target_id, force_n, baseline_n, support_axis, *, threshold_n,
                           force_calibration_id, geometry_calibration_id, measured_s):
        # Uncalibrated raw effort/current cannot establish support.
        if not force_calibration_id or not 0 <= self.store.clock()-measured_s <= .2:
            raise AgentError("uncalibrated_contact", "Fresh calibrated force evidence required")
        delta, axis = np.asarray(force_n, float)-np.asarray(baseline_n, float), np.asarray(support_axis, float)
        if delta.shape != (3,) or axis.shape != (3,) or not np.isfinite([delta, axis]).all() or np.linalg.norm(axis) == 0 or not math.isfinite(threshold_n) or threshold_n <= 0:
            raise AgentError("invalid_contact", "Invalid force/axis/threshold")
        value = bool(delta @ (axis/np.linalg.norm(axis)) >= threshold_n)
        self.store.update(DetectorEvidence("supported", value, object_id, target_id, measured_s,
                                            "calibrated_force:" + force_calibration_id, geometry_calibration_id))
        return value

    def placement(self, object_id, target_id, interior_bounds_m, *, stable_s=.4, tolerance_m=.005, clearance_m=.08):
        from .g1_manipulation import bounds
        lo, hi = bounds(interior_bounds_m)
        rows = list(self.tracks.get(object_id, ()))
        now = self.store.clock()
        rows = [r for r in rows if 0 <= now-r.captured_s <= stable_s+.3]
        value = None
        if len(rows) >= 3 and rows[-1].captured_s-rows[0].captured_s >= stable_s and now-rows[-1].captured_s <= .2:
            latest = rows[-1]
            obj_lo, obj_hi = np.asarray(latest.bounds_m, float)
            inside = np.all(obj_lo >= lo-1e-9) and np.all(obj_hi <= hi+1e-9)
            stable = max(np.linalg.norm(np.array(r.center_m)-latest.center_m) for r in rows) <= tolerance_m
            withdrawn = np.linalg.norm(np.array(latest.center_m)-latest.tcp_m) >= clearance_m
            value = bool(inside and stable and withdrawn and all(not r.gripper_closed for r in rows))
            self.store.update(DetectorEvidence("released", bool(withdrawn and not latest.gripper_closed), object_id, target_id,
                                                latest.captured_s, latest.source + ":object_track", latest.calibration_id))
            self.store.update(DetectorEvidence("placement", value, object_id, target_id, latest.captured_s,
                                                latest.source + ":stable_inside_container", latest.calibration_id))
        return value
