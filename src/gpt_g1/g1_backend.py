"""Feedback-driven finite G1 actions using a persistent transport and cache.

Native read-only sessions are usable for observation/preview. Tests inject a
fake transport, exercising the same tracking/settling/stopping code. No device
feedback is replaced with mock grasp or support success.
The dedicated wrist trial also uses this backend with tighter motion limits.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass
from pathlib import Path
import threading
import time
import uuid

from .agent_contracts import AgentError, digest, number
from .g1_feedback import EvidenceStore, FeedbackCache, arm_positions, validate_parts


@dataclass(frozen=True)
class G1Observation:
    observation_id: str
    captured_monotonic_s: float
    state: dict
    identity: dict
    validation_scope: str
    entities: tuple = ()

    def to_dict(self):
        return {"observation_id": self.observation_id, "captured_monotonic_s": self.captured_monotonic_s,
                "state": copy.deepcopy(self.state), "identity": dict(self.identity),
                "joint_unit": "radian", "length_unit": "meter", "coordinate_frame": "base_link",
                "validation_scope": self.validation_scope, "entities": copy.deepcopy(list(self.entities)),
                "grasp_verified": None, "placement_verified": None, "hardware_execution_ready": False}

    def require_fresh(self, now, max_age_s=2):
        if not 0 <= now - self.captured_monotonic_s <= max_age_s:
            raise AgentError("stale_observation", "Obtain a fresh robot observation")

    def binding(self):
        return digest({"identity": self.identity, "joints": self.state.get("arms", {}).get("message", {}).get("position")})


class G1Backend:
    def __init__(self, cache: FeedbackCache, transport, kinematics, *, scope="hardware_observation_only",
                 motion_limits=None, tracking_error_rad=.06, endpoint_error_rad=.005):
        self.cache, self.transport, self.kinematics = cache, transport, kinematics
        self.execution_scope = scope
        self.evidence = EvidenceStore(cache.clock)
        self._owner = None
        self._arm_active = False
        self._side = "left"
        self.video_recorder = None
        self._video_action_error = None
        self.identity = {"robot_model": "AGIBOT_G1", "urdf_sha256": kinematics.model_id,
                         "tcp_calibration": "unverified", "camera_calibration": "unverified"}
        self.geometry = None
        self.perception = None
        limits = motion_limits if motion_limits is not None else {"velocity": .1, "acceleration": .15, "jerk": .6}
        if not isinstance(limits, dict) or set(limits) != {"velocity", "acceleration", "jerk"}:
            raise AgentError("invalid_limits", "Provide velocity, acceleration and jerk limits")
        self.motion_limits = {key: number(limits[key], key, 1e-5, maximum)
                              for key, maximum in (("velocity", .1), ("acceleration", .15), ("jerk", .6))}
        self.tracking_error_rad = number(tracking_error_rad, "tracking_error_rad", .001, .06)
        self.endpoint_error_rad = number(endpoint_error_rad, "endpoint_error_rad", .0001, .005)

    @property
    def virtual_time_s(self):
        return self.cache.clock()

    @property
    def can_command(self):
        return self.transport.can_command

    def bind_owner(self):
        self._owner = threading.get_ident()
        self.transport.bind_owner()

    def observe(self):
        entities = []
        if self.geometry:
            with self.geometry._lock:
                for group, kind in (("objects", "object"), ("targets", "container")):
                    for entity_id, row in self.geometry.data[group].items():
                        entities.append({**copy.deepcopy(row), "entity_id": entity_id, "kind": kind})
        return G1Observation("obs_" + uuid.uuid4().hex, time.monotonic(), self.cache.snapshot(),
                             dict(self.identity), self.execution_scope, tuple(entities))

    def geometry_status(self):
        if self.geometry is None:
            return {"configured": False, "hardware_execution_ready": False,
                    "missing": ["device_bound_camera_calibration", "installed_tool_tcp", "tracked_object_and_container",
                                "complete_scene_collision_geometry", "independent_contact_and_result_detectors"]}
        result = self.geometry.status(self.cache.clock())
        result["perception"] = ({"processed_frames": self.perception.processed_frames, "recent_errors": list(self.perception.errors)}
                                 if self.perception else {"configured": False})
        return result

    def arm_pose(self, side):
        if side not in ("left", "right"):
            raise AgentError("invalid_part", side)
        state = self.cache.snapshot(("arms", "waist"))
        positions = self.kinematics.positions_from_state(state)
        link = f"arm_{side}_link7"
        return {"side": side, "frame": "base_link", "controlled_link": link,
                "base_from_link": self.kinematics.forward(positions)[link].tolist(),
                "joint_positions_rad": list(arm_positions(state, side)),
                "length_unit": "meter", "joint_unit": "radian",
                "pose_kind": "URDF_link_pose", "can_command": self.can_command}

    def save_camera_frame(self, camera, directory):
        from .agent_memory import write_json
        row = getattr(self.transport, "camera_frames", lambda: {})().get(camera)
        if row is None or not 0 <= self.cache.clock()-row["received_monotonic_s"] <= .5:
            raise AgentError("stale_image", "No fresh image available for this camera")
        from .agent_contracts import identifier
        identifier(camera, "camera")
        metadata = {k: v for k, v in row.items() if k != "payload"}
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        stem = camera + "_" + uuid.uuid4().hex
        payload_path = directory / (stem + ".bin")
        payload_path.write_bytes(row["payload"])
        metadata.update({"camera": camera, "artifact": str(payload_path.resolve()), "byte_count": len(row["payload"])})
        try:
            from .g1_perception_worker import decode_frame
            from PIL import Image
            view = Image.fromarray(decode_frame(row))
            view.thumbnail((960, 720))
            view_path = directory / (stem + ".png")
            view.save(view_path)
            metadata["view_artifact"] = str(view_path.resolve())
        except (AgentError, ValueError):
            metadata["view_artifact"] = None
        write_json(directory / (stem + ".json"), metadata)
        return metadata

    def rgbd_status(self):
        from .g1_rgbd import stream_status
        history = getattr(self.transport, "camera_frame_history", lambda: {})()
        return stream_status(history, self.cache.clock(),
                             pairing_policies=getattr(self.transport, 'rgbd_pairing_policies', {}),
                             stream_geometry=getattr(self.transport, 'rgbd_stream_geometry', {}))

    def _rgbd_pair(self, camera):
        if camera not in ("head", "hand_left", "hand_right"):
            raise AgentError("invalid_camera", "Choose head, hand_left or hand_right")
        from .g1_rgbd import matched_rgbd, frame_stream_geometry
        history = getattr(self.transport, "camera_frame_history", lambda: {})()
        now = self.cache.clock()
        policy = getattr(self.transport, 'rgbd_pairing_policies', {}).get(camera)
        pair = matched_rgbd(history, camera, camera + "_depth", now, max_age_s=.35, policy=policy)
        if pair is None:
            raise AgentError("missing_rgbd", "No fresh source-matched RGB/depth pair; inspect rgbd_status")
        rgb, depth = pair
        stream_geometry = frame_stream_geometry(getattr(self.transport, 'rgbd_stream_geometry', {}), camera, rgb, depth)
        if depth.get("color_format") != "RS2_FORMAT_Z16":
            raise AgentError("unsupported_depth", "Expected the deployed Z16 depth format")
        return rgb, depth, stream_geometry, policy

    def save_rgbd_frame(self, camera, directory, *, include_preview=True):
        """Save native RGB/Z16 with an explicit temporal pairing contract."""
        if type(include_preview) is not bool:
            raise AgentError('invalid_argument', 'include_preview must be boolean')
        from .g1_rgbd import pairing_evidence
        from .g1_perception_worker import decode_frame
        from .agent_memory import write_json
        import numpy as np
        from PIL import Image
        rgb, depth, stream_geometry, policy = self._rgbd_pair(camera)
        color_array = decode_frame(rgb) if include_preview or rgb['encoding'] not in ('JPEG', 'PNG') else None
        depth_array = decode_frame(depth, depth_dtype="<u2")
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        stem = camera + "_rgbd_" + uuid.uuid4().hex
        suffix = {"JPEG": ".jpg", "PNG": ".png"}.get(rgb["encoding"], ".png")
        color_path, depth_path = directory/(stem + "_rgb" + suffix), directory/(stem + "_depth.npy")
        if rgb["encoding"] in ("JPEG", "PNG"):
            color_path.write_bytes(rgb["payload"])
        else:
            Image.fromarray(color_array).save(color_path, compress_level=1)
        view_path = color_path
        if include_preview:
            view = Image.fromarray(color_array)
            view.thumbnail((960, 720))
            view_path = directory/(stem + "_view.png")
            view.save(view_path, compress_level=1)
        np.save(depth_path, depth_array, allow_pickle=False)
        result = {"camera": camera, "rgb_artifact": str(color_path.resolve()),
                  "view_artifact": str(view_path.resolve()),
                  "depth_artifact": str(depth_path.resolve()),
                  "rgb": {k: v for k, v in rgb.items() if k != "payload"},
                  "depth": {k: v for k, v in depth.items() if k != "payload"},
                  "captured_monotonic_s": min(row["received_monotonic_s"] for row in (rgb, depth)),
                  "source_pair_verified": True,
                  "pairing": pairing_evidence(rgb, depth, policy),
                  "receipt_gap_s": depth["received_monotonic_s"]-rgb["received_monotonic_s"],
                  "depth_dtype": "<u2", "depth_units": "raw_z16", "depth_scale_m": None,
                  "depth_scale_verified": False, "rgb_depth_registered": False,
                  "calibration_status": "not_established_by_frame_pairing",
                  "depth_nonzero_fraction": float(np.mean(depth_array > 0))}
        if stream_geometry:
            result.update(depth_scale_m=stream_geometry['depth_scale_m'], depth_scale_verified=True,
                          rgb_depth_registered=True, stream_geometry=stream_geometry,
                          calibration_status='stream_geometry_verified_robot_and_contact_geometry_pending')
        write_json(directory/(stem + ".json"), result)
        return result

    def arm_video_recording(self, directory, task, fps=15):
        from .g1_video import ThreeCameraRecorder, UnavailableRecorder
        if self.video_recorder is not None:
            raise AgentError('recording_exists', 'Use a new service and directory for another recording')
        destination = Path(directory).resolve()
        data_root = self.kinematics.path.resolve().parents[2] / 'data'
        if not destination.is_relative_to(data_root) or destination == data_root:
            raise AgentError('invalid_recording_directory', 'Record each trial in a new workspace/data subdirectory')
        if type(fps) is not int or not 1 <= fps <= 30:
            raise AgentError('invalid_argument', 'Recording fps must be an integer from 1 to 30')
        if (destination/'recording.json').exists() or any((destination/f'{c}.mp4').exists()
                for c in ('head', 'hand_left', 'hand_right')) or (destination/'recording_failure.json').exists():
            raise AgentError('recording_exists', 'Recording directory already contains a trial')
        try:
            self.video_recorder = ThreeCameraRecorder(self.transport.camera_frames, destination, task, fps)
        except Exception as exc:
            self.video_recorder = UnavailableRecorder(destination, task, fps, exc)
        return self.video_recorder.status()

    def video_recording_status(self):
        status = self.video_recorder.status() if self.video_recorder else {'state': 'not_armed'}
        if self._video_action_error:
            status = dict(status, recording_complete=False,
                          errors=[*status.get('errors', []), self._video_action_error])
        return status

    def feedback_diagnostics(self):
        try:
            return {'cache':self.cache.diagnostics(),
                    'native_polling':copy.deepcopy(getattr(self.transport,'polling_stats',{}))}
        except Exception as exc:
            return {'diagnostics_unavailable':type(exc).__name__}

    def stop_video_recording(self):
        if self.video_recorder:
            self.video_recorder.close()
        return self.video_recording_status()

    def _begin_video_action(self):
        if self.video_recorder and self._video_action_error is None:
            try:
                self.video_recorder.begin_action()
            except Exception as exc:
                # Recording is an observer. Preserve its failure in memory; no
                # disk I/O, retry or recorder error may interrupt actuation.
                self._video_action_error = {'error':str(exc), 'phase':'action_trigger',
                                            'execution_dependency':False}

    def _check(self, cancel, deadline):
        if self._owner != threading.get_ident():
            raise AgentError("owner_conflict", "Commands must come from the runtime worker")
        if not self.can_command:
            raise AgentError("read_only", "This G1 transport cannot execute commands")
        if cancel.is_set():
            raise AgentError("cancelled", "Task cancellation requested")
        if self.cache.clock() >= deadline:
            raise AgentError("action_timeout", "Feedback did not satisfy the completion condition before deadline")

    def _wait(self, seconds, cancel):
        if hasattr(self.transport, "advance"):
            self.transport.advance(seconds)
        else:
            cancel.wait(seconds)

    def move(self, side, path, timeout_s, cancel, emit, evidence_guard=None, *, start_not_after_s=None):
        self._side = side
        deadline = self.cache.clock() + path.duration_s + timeout_s
        self._check(cancel, deadline)
        state = validate_parts(self.cache, side, arm=True)
        start_tolerance = .002 if start_not_after_s is not None else .01
        if max(abs(a-b) for a, b in zip(arm_positions(state, side), path.waypoints[0])) > start_tolerance:
            raise AgentError("stale_plan", "Measured joints no longer match the trajectory start")
        if evidence_guard:
            evidence_guard()
        self._begin_video_action()
        if start_not_after_s is not None and self.cache.clock() > start_not_after_s:
            raise AgentError('visual_target_expired', 'Observation expired before the first trajectory command')
        self._arm_active = True
        self.transport.arm_target(side, path.waypoints[0])
        emit("command_sent", {"action": "joint_path", "side": side})
        start = self.cache.clock()  # Synchronous stage logging is outside the servo loop.
        count, max_cycle_s = 1, 0.0
        previous_tick = start
        settled_start = None
        last_source = None
        while True:
            self._check(cancel, deadline)
            tick = self.cache.clock()
            if tick - previous_tick > .12:
                raise AgentError("command_cycle_stalled", "Joint stream missed its allowed cycle interval")
            max_cycle_s = max(max_cycle_s, tick-previous_tick)
            previous_tick = tick
            state = validate_parts(self.cache, side, arm=True)
            if evidence_guard:
                evidence_guard()
            elapsed = min(path.duration_s, max(0, tick-start))
            target = path.sample(elapsed)
            actual = arm_positions(state, side)
            if max(abs(a-b) for a, b in zip(actual, target)) > self.tracking_error_rad:
                raise AgentError("tracking_error", "Measured joints are not following the planned path")
            self.transport.arm_target(side, target)
            count += 1
            stamp = state["arms"]["source_stamp_ns"]
            if elapsed == path.duration_s and stamp != last_source:
                error = max(abs(a-b) for a, b in zip(actual, path.waypoints[-1]))
                settled_start = (settled_start if settled_start is not None else tick) if error < self.endpoint_error_rad else None
                if settled_start is not None and tick - settled_start >= .18:
                    break
            last_source = stamp
            self._wait(.02, cancel)
        self._arm_active = False
        emit("target_reached", {"side": side, "joint_error_max_rad": error, "samples_sent": count,
                                "max_command_cycle_s": max_cycle_s, "feedback_source_stamp_ns": stamp,
                                "feedback_diagnostics":self.feedback_diagnostics()})

    def gripper(self, side, target, expected_raw, timeout_s, cancel, emit):
        self._side = side
        deadline = self.cache.clock() + timeout_s
        self._check(cancel, deadline)
        state = validate_parts(self.cache, side, gripper=True)
        before_stamp = state[side]["source_stamp_ns"]
        before_raw = state[side]["message"]["end_state"][0]["position"]
        started = self.cache.clock()
        self._begin_video_action()
        self.transport.gripper_target(side, target)
        emit("command_sent", {"action": "gripper", "side": side, "target_normalized": target})
        samples = []
        last_stamp = before_stamp
        while True:
            self._check(cancel, deadline)
            state = validate_parts(self.cache, side, gripper=True)
            row = state[side]
            motor = row["message"]["end_state"][0]
            stamp, now = row["source_stamp_ns"], self.cache.clock()
            if stamp != last_stamp and row["received_monotonic_s"] > started:
                # OmniPicker status 2 is stalled, distinct from its fault code.
                # Stable contact is observable feedback, not proof of a grasp.
                if motor["status"] in (0, 2) and (expected_raw is None or expected_raw[0] <= motor["position"] <= expected_raw[1]):
                    samples.append((now, motor["position"]))
                    samples = [sample for sample in samples if now - sample[0] <= .4]
                    if len(samples) >= 3 and samples[-1][0]-samples[0][0] >= .25 and max(v for _, v in samples)-min(v for _, v in samples) <= .6:
                        emit("gripper_target_reached" if expected_raw is not None else "gripper_feedback_settled",
                             {"side": side, "raw_position": motor["position"], "expected_raw": expected_raw,
                              "before_raw_position": before_raw, "target_normalized": target,
                              "raw_status": motor["status"], "stalled": motor["status"] == 2,
                              "response_changed": abs(motor["position"] - before_raw) > .3,
                              "target_position_verified": expected_raw is not None,
                              "feedback_source_stamp_ns": stamp, "grasp_verified": None})
                        return
                else:
                    samples.clear()
                last_stamp = stamp
            self._wait(.025, cancel)

    def resume_motion(self, side, timeout_s, cancel, emit):
        """Explicit STOP-to-SERVO request with stationary feedback; never reset."""
        self._side = side
        deadline = self.cache.clock() + timeout_s
        self._check(cancel, deadline)
        state = validate_parts(self.cache, side, arm=True, expected_mode=0)
        before = {s: arm_positions(state, s) for s in ("left", "right")}
        stable_since = self.cache.clock()
        while self.cache.clock() - stable_since < .2:
            self._check(cancel, deadline)
            self._wait(.02, cancel)
            state = validate_parts(self.cache, side, arm=True, expected_mode=0)
            if any(max(abs(a-b) for a, b in zip(before[s], arm_positions(state, s))) > .003 for s in before):
                raise AgentError("moving_robot", "Arm feedback changed while preparing SERVO")
        self._check(cancel, deadline)
        self._arm_active = True
        started = self.cache.clock()
        self.transport.motion_resume()
        emit("command_sent", {"action": "resume_motion", "requested_mode": 1})
        while True:
            self._check(cancel, deadline)
            state = self.cache.snapshot(("arms", "motion", "body"))
            mode = state["motion"]["message"].get("mode")
            validate_parts(self.cache, side, arm=True, expected_mode=mode if mode in (0, 1) else 1)
            if any(max(abs(a-b) for a, b in zip(before[s], arm_positions(state, s))) > .003 for s in before):
                raise AgentError("moving_robot", "Arms moved during SERVO acknowledgement")
            if mode == 1 and state["motion"]["received_monotonic_s"] > started:
                self._arm_active = False
                emit("motion_mode_confirmed", {"mode": 1, "side": side})
                return
            self._wait(.02, cancel)

    def request_stop(self, side, cancel, emit):
        self._side = side
        self._check(cancel, self.cache.clock() + 2)
        self._arm_active = True
        result = self.stop("explicit_stop")
        emit("command_sent", {"action": "stop_motion"})
        emit("motion_stop_result", result)
        if not result.get("stop_confirmed"):
            raise AgentError("stop_unconfirmed", "STOP was sent without stationary acknowledgement")

    def stop(self, reason):
        if not self._arm_active:
            return {"stop_confirmed": None, "reason": "No active arm stream; gripper stop is not a validated device capability"}
        self.transport.motion_stop()
        started, deadline = self.cache.clock(), self.cache.clock() + 2.0
        stable_start = None
        baseline = None
        last_stamp = None
        while self.cache.clock() < deadline:
            try:
                state = self.cache.snapshot(("arms", "motion"))
                position = arm_positions(state, self._side)
                stamp = state["arms"]["source_stamp_ns"]
                if state["motion"]["message"].get("mode") == 0 and state["motion"]["received_monotonic_s"] > started and stamp != last_stamp:
                    if baseline is None or max(abs(a-b) for a, b in zip(position, baseline)) > .003:
                        baseline, stable_start = position, self.cache.clock()
                    elif self.cache.clock() - stable_start >= .2:
                        self._arm_active = False
                        return {"stop_confirmed": True, "mode": 0, "observed_stationary_s": self.cache.clock()-stable_start,
                                "validation_scope": self.execution_scope}
                else:
                    if state["motion"]["message"].get("mode") != 0:
                        baseline = stable_start = None
                last_stamp = stamp
            except AgentError:
                baseline = stable_start = None
            self._wait(.02, threading.Event())
        return {"stop_confirmed": False, "reason": "No fresh stopped-mode and stationary-joint evidence within deadline"}
