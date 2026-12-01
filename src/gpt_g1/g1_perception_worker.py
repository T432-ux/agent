"""Background calibrated RGB-D tracking and independent skill result evidence.

Color profiles are configured detectors for controlled scenes, not open-world
semantic recognition. Ambiguous masks and unavailable depth/contact remain
unknown. This worker never publishes robot commands or invokes a language model.
"""
from __future__ import annotations

from collections import deque
from dataclasses import replace
import json
from pathlib import Path
import threading

import numpy as np

from .agent_contracts import AgentError
from .g1_kinematics import transform
from .g1_perception import CameraGeometry, ObjectTrack, ResultDetectors, localize_mask


def decode_frame(row, *, depth_dtype=None):
    import cv2
    payload = row["payload"]
    shape = (row["height"], row["width"])
    if depth_dtype:
        if depth_dtype not in ("<u2", ">u2", "<f4", ">f4") or row["encoding"] != "UNCOMPRESSED":
            raise AgentError("unsupported_depth", "An explicit native depth encoding and dtype is required")
        data = np.frombuffer(payload, dtype=depth_dtype)
        if data.size != shape[0]*shape[1]:
            raise AgentError("image_mismatch", "Depth payload length does not match its dimensions")
        return data.reshape(shape)
    if row["encoding"] in ("JPEG", "PNG"):
        image = cv2.imdecode(np.frombuffer(payload, np.uint8), cv2.IMREAD_COLOR)
        if image is None or image.shape[:2] != shape:
            raise AgentError("invalid_image", "Camera image cannot be decoded")
        return cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
    if row["encoding"] == "UNCOMPRESSED" and row["color_format"] in ("RGB", "BGR"):
        image = np.frombuffer(payload, np.uint8).reshape(*shape, 3)
        return image if row["color_format"] == "RGB" else image[:, :, ::-1]
    raise AgentError("unsupported_image", "Unsupported color encoding")


def color_mask(rgb, profile):
    import cv2
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    low, high = np.asarray(profile["hsv_low"], float), np.asarray(profile["hsv_high"], float)
    if (low.shape != (3,) or high.shape != (3,) or not np.isfinite([low, high]).all()
            or np.any(low < 0) or np.any(high > [179, 255, 255]) or np.any(low > high)):
        raise AgentError("invalid_detector_profile", "HSV range must be explicit and ordered")
    mask = cv2.inRange(hsv, low.astype(np.uint8), high.astype(np.uint8))
    if "roi_px" in profile:
        roi = profile["roi_px"]
        if (not isinstance(roi, (list, tuple)) or len(roi) != 4 or any(type(v) is not int for v in roi)
                or not 0 <= roi[0] < roi[2] <= mask.shape[1] or not 0 <= roi[1] < roi[3] <= mask.shape[0]):
            raise AgentError("invalid_detector_profile", "ROI must be integer x0,y0,x1,y1 within the image")
        window = np.zeros_like(mask)
        window[roi[1]:roi[3], roi[0]:roi[2]] = 255
        mask &= window
    morphology = profile.get("closing_pixels", 0)
    if type(morphology) is not int or morphology not in (0, 3, 5):
        raise AgentError("invalid_detector_profile", "Mask closing must be 0, 3 or 5 pixels")
    if morphology:
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((morphology, morphology), np.uint8))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    candidates = [i for i in range(1, count) if stats[i, 4] >= profile.get("min_pixels", 100)]
    if len(candidates) != 1:
        raise AgentError("ambiguous_detection", "Expected exactly one matching region for this detector profile")
    return labels == candidates[0]


class PerceptionWorker:
    def __init__(self, backend, profile, *, frame_source=None, force_source=None):
        self.backend, self.profile = backend, profile
        self.frame_source = frame_source or backend.transport.camera_frames
        self._native_pairs = frame_source is None and hasattr(backend.transport, "camera_frame_history")
        self.force_source = force_source
        self.detectors = ResultDetectors(backend.evidence)
        self.camera = CameraGeometry(**profile["camera_geometry"])
        self.camera.validate()
        if backend.geometry is None or self.camera.calibration_id != backend.geometry.calibration_id:
            raise AgentError("calibration_mismatch", "Perception must match the loaded camera/TCP bundle")
        self.errors = deque(maxlen=20)
        self._stop, self._thread = threading.Event(), None
        self._last_frame = None
        self.processed_frames = 0

    def tick(self):
        """Process each advancing RGB-D pair once; usable with recorded frames."""
        if self._native_pairs:
            from .g1_rgbd import matched_rgbd
            pair = matched_rgbd(self.backend.transport.camera_frame_history(), self.profile["rgb_camera"],
                                self.profile["depth_camera"], self.backend.cache.clock())
            rgb_row, depth_row = pair if pair else (None, None)
        else:
            frames = self.frame_source()
            rgb_row, depth_row = frames.get(self.profile["rgb_camera"]), frames.get(self.profile["depth_camera"])
        if rgb_row is None or depth_row is None:
            raise AgentError("missing_rgbd", "Both configured color and depth subscriptions are required")
        key = (rgb_row["frame_count"], depth_row["frame_count"])
        if self._last_frame and (key[0] <= self._last_frame[0] or key[1] <= self._last_frame[1]):
            return
        self._last_frame = key
        now = self.backend.cache.clock()
        rgb, depth = decode_frame(rgb_row), decode_frame(depth_row, depth_dtype=self.profile["depth_dtype"])
        state = self.backend.cache.snapshot(("arms", "head", "waist", self.profile["side"]))
        positions = self.backend.kinematics.positions_from_state(state)
        camera = self.camera
        if "mount_link" in self.profile:
            base_from_camera = self.backend.kinematics.forward(positions)[self.profile["mount_link"]] @ transform(self.profile["link_from_camera"])
            camera = replace(camera, base_from_camera=base_from_camera.tolist())
        elif self.profile.get("fixed_external_camera") is not True:
            raise AgentError("camera_pose_unknown", "A moving camera needs its calibrated link mount")
        tcp = self.backend.kinematics.tcp(positions, self.profile["side"], self.backend.geometry.data["link_to_tcp"][self.profile["side"]])[:3, 3]
        raw = state[self.profile["side"]]["message"]["end_state"][0]["position"]
        interval = self.backend.geometry.data["gripper_profiles"][self.profile["side"]]["close"]["expected_raw"]
        closed = bool(interval[0] <= raw <= interval[1])
        for object_id, profile in self.profile["objects"].items():
            localized = localize_mask(depth, color_mask(rgb, profile), camera,
                                      rgb_time_s=rgb_row["received_monotonic_s"], depth_time_s=depth_row["received_monotonic_s"], now_s=now)
            # The offset/extent must be measured for this detector/view. Visible
            # surface center alone is not a complete object pose or size.
            offset = np.asarray(profile["surface_to_center_m"], float)
            extent = np.asarray(profile["full_extent_m"], float)
            if offset.shape != (3,) or extent.shape != (3,) or not np.isfinite([offset, extent]).all() or np.any(extent <= 0):
                raise AgentError("invalid_detector_profile", "Measured object-center offset and full extent required")
            center = np.array(localized["center_m"]) + offset
            measured_bounds = [center-extent/2, center+extent/2]
            measured_s = localized["captured_monotonic_s"]
            self.backend.geometry.update_object(object_id, center, measured_bounds, measured_s, key[0], camera.calibration_id)
            track = ObjectTrack(object_id, tuple(center), tuple(tuple(v) for v in measured_bounds), tuple(tcp), closed,
                                measured_s, key[0], camera.calibration_id, "rgbd_color_profile_receipt_clock")
            self.detectors.add_track(track)
            self.detectors.grasp(object_id)
            for target_id, target in self.backend.geometry.data["targets"].items():
                self.detectors.placement(object_id, target_id, target["interior_bounds_m"])
        for target_id, profile in self.profile.get("targets", {}).items():
            localized = localize_mask(depth, color_mask(rgb, profile), camera,
                                      rgb_time_s=rgb_row["received_monotonic_s"], depth_time_s=depth_row["received_monotonic_s"], now_s=now)
            # Preserve measured interior dimensions; track the rigid target's
            # translation from the calibrated feature-to-interior offset.
            center = np.array(localized["center_m"]) + np.asarray(profile["surface_to_interior_center_m"], float)
            extent = np.asarray(profile["interior_extent_m"], float)
            from .g1_manipulation import bounds
            interior = bounds([center-extent/2, center+extent/2]).tolist()
            with self.backend.geometry._lock:
                self.backend.geometry.data["targets"][target_id].update(interior_bounds_m=interior,
                    captured_monotonic_s=localized["captured_monotonic_s"], frame_sequence=key[0])
        self.processed_frames += 1

    def _run(self):
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception as exc:
                self.errors.append({"time_s": self.backend.cache.clock(), "error": getattr(exc, "code", type(exc).__name__)})
            # Contact evidence is independent of camera availability/frame rate.
            if self.force_source:
                try:
                    force = self.force_source()
                    if force:
                        self.detectors.support_from_force(**force)
                except Exception as exc:
                    self.errors.append({"time_s": self.backend.cache.clock(), "error": getattr(exc, "code", type(exc).__name__)})
            self._stop.wait(.03)

    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="g1-local-perception", daemon=True)
            self._thread.start()

    def close(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
            if self._thread.is_alive():
                raise AgentError("shutdown_timeout", "Perception worker has not stopped")


def force_file_source(path):
    """Read an atomically replaced calibrated sensor record, preserving its time."""
    return lambda: json.loads(Path(path).read_text())
