"""Scene-bound IK/collision compilation into one finite feedback-driven skill.

Geometry is supplied by calibrated detectors or explicit measurement bundles.
Candidates may be previewed, but neither loading a bundle nor planning promotes
its physical validation status. Absolute demonstration paths are not replayed.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
import threading

import numpy as np

from .agent_contracts import AgentError, identifier, number
from .agent_contracts import digest
from .agent_trajectory import interpolate
from .g1_collision import CollisionChecker, search_joint_path
from .g1_feedback import arm_positions
from .g1_kinematics import transform


def bounds(value):
    result = np.asarray(value, float)
    if result.shape != (2, 3) or not np.isfinite(result).all() or np.any(result[0] >= result[1]):
        raise AgentError("invalid_geometry", "Expected increasing finite 3-D bounds in meters")
    return result


class SceneGeometry:
    def __init__(self, data, kinematics):
        self.data, self.kinematics = copy.deepcopy(data), kinematics
        self._lock = threading.RLock()
        if data.get("schema_version") != "g1-geometry-v1":
            raise AgentError("invalid_geometry", "Expected g1-geometry-v1")
        self.identity = data["identity"]
        if self.identity.get("urdf_sha256") != kinematics.model_id:
            raise AgentError("model_mismatch", "Geometry bundle belongs to a different URDF")
        for name in ("camera_calibration", "tcp_calibration"):
            identifier(self.identity.get(name), name)
        self.calibration_id = self.identity["camera_calibration"] + "." + self.identity["tcp_calibration"]
        for side, tcp in data["link_to_tcp"].items():
            if side not in ("left", "right"):
                raise AgentError("invalid_geometry", "Unknown TCP side")
            transform(tcp)
        for obj in data.get("objects", {}).values():
            transform(obj["base_from_object"])
            transform(obj["object_from_tcp"])
            bounds(obj["bounds_m"])
        for target in data.get("targets", {}).values():
            bounds(target["interior_bounds_m"])
        self.checker = CollisionChecker(kinematics, data.get("srdf"))

    @classmethod
    def load(cls, path, kinematics):
        path = Path(path).resolve()
        data = json.loads(path.read_text())
        if data.get("srdf"):
            data["srdf"] = str((path.parent / data["srdf"]).resolve())
        return cls(data, kinematics)

    def status(self, now):
        with self._lock:
            missing = []
            for flag in ("scene_complete", "installed_tool_complete"):
                if self.data.get(flag) is not True:
                    missing.append(flag)
            for group in ("objects", "targets"):
                if not self.data.get(group):
                    missing.append(group)
                for name, row in self.data.get(group, {}).items():
                    if not 0 <= now-row.get("captured_monotonic_s", -1e9) <= .5:
                        missing.append("fresh_track:" + name)
            return {"configured": True, "identity": self.identity, "missing": missing,
                    "hardware_execution_ready": False, "calibration_status": self.data.get("calibration_status", "candidate"),
                    "physical_validation": "requires independent device-bound calibration and action trials"}

    def binding(self, object_id, target_id):
        with self._lock:
            return {"object_pose": copy.deepcopy(self.data["objects"][object_id]["base_from_object"]),
                    "target_bounds": copy.deepcopy(self.data["targets"][target_id]["interior_bounds_m"]),
                    "static_geometry": digest({k: self.data.get(k) for k in ("identity", "obstacles", "link_to_tcp", "attached_tool_bounds")})}

    def validate_binding(self, binding, object_id, target_id, now, *, check_object=True):
        missing = self.status(now)["missing"]
        if missing:
            raise AgentError("stale_geometry", ", ".join(missing))
        current = self.binding(object_id, target_id)
        if current["static_geometry"] != binding["static_geometry"]:
            raise AgentError("stale_geometry", "Calibration, tool or obstacle geometry changed")
        if np.max(np.abs(np.array(current["target_bounds"])-binding["target_bounds"])) > .005:
            raise AgentError("stale_geometry", "Container moved after planning")
        if check_object and np.max(np.abs(np.array(current["object_pose"])-binding["object_pose"])) > .005:
            raise AgentError("stale_geometry", "Object moved after planning")

    def update_object(self, object_id, center_m, bounds_m, captured_s, frame_sequence, calibration_id):
        if calibration_id != self.calibration_id:
            raise AgentError("calibration_mismatch", "Track is not bound to this scene/TCP calibration")
        with self._lock:
            row = self.data["objects"][object_id]
            if captured_s <= row.get("captured_monotonic_s", -1e9) or frame_sequence <= row.get("frame_sequence", -1):
                raise AgentError("repeated_image", "Scene tracks must advance")
            center = np.asarray(center_m, float)
            new_bounds = bounds(bounds_m)
            old = transform(row["base_from_object"])
            old[:3, 3] = center
            row.update(base_from_object=old.tolist(), bounds_m=new_bounds.tolist(),
                       captured_monotonic_s=captured_s, frame_sequence=frame_sequence)

    def compile(self, world, object_id, target_id, side, now):
        """Compile all key poses at once; no model calls during local execution."""
        identifier(object_id, "object_id"); identifier(target_id, "target_id")
        if side not in ("left", "right"):
            raise AgentError("invalid_part", side)
        with self._lock:
            data = copy.deepcopy(self.data)
        missing = self.status(now)["missing"]
        if missing:
            raise AgentError("geometry_prerequisites", ", ".join(missing))
        if object_id not in data["objects"] or target_id not in data["targets"] or side not in data["link_to_tcp"]:
            raise AgentError("unknown_geometry", "Object, container or installed TCP is not configured")
        obj, target = data["objects"][object_id], data["targets"][target_id]
        if not obj.get("full_extent_measured") or not target.get("interior_measured"):
            raise AgentError("geometry_prerequisites", "Visible surface points do not prove full object size or box interior")
        tcp = transform(data["link_to_tcp"][side])
        grasp = transform(obj["base_from_object"]) @ transform(obj["object_from_tcp"])
        lo, hi = bounds(target["interior_bounds_m"])
        obj_lo, obj_hi = bounds(obj["bounds_m"])
        if np.any(obj_hi-obj_lo + .02 > hi-lo):
            raise AgentError("object_does_not_fit", "Measured object cannot fit inside container with margin")
        clear = number(data.get("approach_clearance_m", .08), "approach_clearance_m", .03, .3)
        destination = np.array([(lo[0]+hi[0])/2, (lo[1]+hi[1])/2, lo[2]+(obj_hi[2]-obj_lo[2])/2])
        place = grasp.copy()
        place[:3, 3] += destination - transform(obj["base_from_object"])[:3, 3]
        approach, lift, over, withdraw = [pose.copy() for pose in (grasp, grasp, place, place)]
        travel_z = max(grasp[2, 3], place[2, 3], hi[2]) + clear
        approach[2, 3] += clear
        lift[2, 3] += .03
        raised = lift.copy()
        raised[2, 3] = over[2, 3] = withdraw[2, 3] = travel_z
        positions = self.kinematics.positions_from_state(world.state)
        start = list(arm_positions(world.state, side))
        q = start
        reports, steps = [], []
        gripper = data["gripper_profiles"][side]
        tools = [(a["link"], a["link_from_bound"], a["radius_m"]) for a in data.get("attached_tool_bounds", [])]
        if not tools:
            raise AgentError("geometry_prerequisites", "Installed tool collision bounds are required")
        obstacle_list = [(o["id"], *bounds(o["bounds_m"])) for o in data.get("obstacles", [])]
        guard = lambda predicate: {"predicate": predicate, "object_id": object_id,
                                  "target_id": target_id if predicate != "grasp" else None, "calibration_id": self.calibration_id}

        def joint_step(poses, *, carrying=False, guards=()):
            nonlocal q
            segment_start = list(q)
            waypoints = []
            attached = list(tools)
            if carrying:
                link_from_object = tcp @ np.linalg.inv(transform(obj["object_from_tcp"]))
                attached.append((f"arm_{side}_link7", link_from_object.tolist(), float(np.linalg.norm(obj_hi-obj_lo)/2)))
            def free(a, b):
                path = interpolate([np.asarray(a, float).tolist(), np.asarray(b, float).tolist()], coordinate_unit="radian", velocity=.1, acceleration=.15, jerk=.6)
                report = self.checker.path_check(path, positions, side, obstacles=obstacle_list, attached=attached,
                                                 scene_complete=True, installed_tool_complete=True)
                return report["sampled_collision_free"]
            for pose in poses:
                goal = self.kinematics.inverse(pose, positions, side, tcp, seed=q).tolist()
                route = search_joint_path(q, goal, *self.kinematics.limits(side), free, iterations=100)
                waypoints.extend(route[1:]); q = goal
            path = interpolate([segment_start] + waypoints, coordinate_unit="radian", velocity=.1, acceleration=.15, jerk=.6)
            blended = self.checker.path_check(path, positions, side, obstacles=obstacle_list, attached=attached,
                                              scene_complete=True, installed_tool_complete=True)
            if not blended["sampled_collision_free"]:
                raise AgentError("blended_path_collision", "The continuous blended path fails the collision bound check")
            steps.append({"kind": "joint_path", "waypoints_rad": waypoints, "requires": list(guards), "timeout_s": 4})
            reports.append({"carrying_object": carrying, "waypoints": len(waypoints), "edges_checked": True, "blended_path": blended})

        def grip(profile, guards=()):
            entry = gripper[profile]
            steps.append({"kind": "gripper", "target_normalized": entry["target_normalized"],
                          "expected_raw": entry["expected_raw"], "requires": list(guards), "timeout_s": 4})

        def verify(predicate):
            steps.append({"kind": "verify", **guard(predicate), "timeout_s": 3})

        grip("open")
        joint_step([approach, grasp])
        grip("close")
        # The bounded test lift produces the visual-following evidence; requiring
        # that evidence before any lift would deadlock the grasp detector.
        joint_step([lift], carrying=True)
        verify("grasp")
        joint_step([raised, over, place], carrying=True, guards=[guard("grasp")])
        verify("supported")
        grip("open", [guard("supported")])
        joint_step([withdraw])
        verify("released")
        verify("placement")
        return {"skill_id": f"g1.sequence.{side}.v1", "observation_id": world.observation_id,
                "steps": steps, "constraints": {"allowed_parts": [f"{side}_arm", f"{side}_gripper"], "plan_ttl_s": 30}}, {
                    "object_id": object_id, "target_id": target_id, "calibration_id": self.calibration_id,
                    "scene_binding": self.binding(object_id, target_id),
                    "collision_checks": reports, "continuous_collision_certified": False,
                    "result_predicates": ["grasp", "supported", "released", "placement"]}
