"""G1 URDF FK/IK with explicit link-to-TCP transforms and offline validation."""
from __future__ import annotations

import hashlib
from pathlib import Path
import xml.etree.ElementTree as ET

import numpy as np
from scipy.optimize import least_squares
from scipy.spatial.transform import Rotation

from .agent_contracts import AgentError
from .g1_feedback import arm_positions


def transform(value):
    matrix = np.asarray(value, dtype=float)
    if (matrix.shape != (4, 4) or not np.isfinite(matrix).all() or not np.allclose(matrix[3], [0, 0, 0, 1])
            or not np.allclose(matrix[:3, :3].T @ matrix[:3, :3], np.eye(3), atol=1e-6)
            or not np.isclose(np.linalg.det(matrix[:3, :3]), 1, atol=1e-6)):
        raise AgentError("invalid_transform", "Expected a finite rigid transform in meters")
    return matrix


def origin(element):
    result = np.eye(4)
    if element is not None:
        result[:3, 3] = np.fromstring(element.get("xyz", "0 0 0"), sep=" ")
        result[:3, :3] = Rotation.from_euler("xyz", np.fromstring(element.get("rpy", "0 0 0"), sep=" ")).as_matrix()
    return result


class G1Kinematics:
    def __init__(self, urdf: Path):
        self.path = Path(urdf)
        self.model_id = hashlib.sha256(self.path.read_bytes()).hexdigest()
        self.root = ET.parse(self.path).getroot()
        self.joints = self.root.findall("joint")
        self.by_name = {j.get("name"): j for j in self.joints}
        self.names = {side: tuple(f"idx{base+i}_arm_{short}_joint{i}" for i in range(1, 8))
                      for side, short, base in (("left", "l", 20), ("right", "r", 60))}
        self._chain = []
        known, remaining = {"base_link"}, list(self.joints)
        while remaining:
            before = len(remaining)
            for joint in remaining[:]:
                parent, child = joint.find("parent").get("link"), joint.find("child").get("link")
                if parent not in known:
                    continue
                axis_node = joint.find("axis")
                axis = np.fromstring(axis_node.get("xyz", "1 0 0") if axis_node is not None else "1 0 0", sep=" ")
                if joint.get("type") == "fixed":
                    axis = np.array([1., 0., 0.])
                elif axis.shape != (3,) or not np.isfinite(axis).all() or np.linalg.norm(axis) < 1e-12:
                    raise AgentError("invalid_urdf", "Moving joint has an invalid axis")
                self._chain.append((parent, child, joint.get("name"), joint.get("type"), origin(joint.find("origin")), axis/np.linalg.norm(axis)))
                known.add(child)
                remaining.remove(joint)
            if len(remaining) == before:
                raise AgentError("invalid_urdf", "Disconnected joint graph")

    def limits(self, side):
        return tuple(tuple(float(self.by_name[n].find("limit").get(key)) for n in self.names[side])
                     for key in ("lower", "upper"))

    def positions_from_state(self, state):
        values = {}
        for side in ("left", "right"):
            values.update(zip(self.names[side], arm_positions(state, side)))
        for key, mappings in (("head", {"joint_head_yaw": "idx11_head_joint1", "joint_head_pitch": "idx12_head_joint2"}),
                              ("waist", {"joint_lift_body": "idx01_body_joint1", "joint_body_pitch": "idx02_body_joint2"})):
            message = state[key]["message"]
            names, motors = message.get("name", []), message.get("motor_states", [])
            if len(names) != len(motors) or not mappings.keys() <= set(names):
                raise AgentError("invalid_joint_feedback", f"Unknown {key} layout")
            for name, urdf_name in mappings.items():
                values[urdf_name] = float(motors[names.index(name)]["position"])
        return values

    def forward(self, positions: dict):
        output = {"base_link": np.eye(4)}
        for parent, child, name, kind, offset, axis in self._chain:
            motion = np.eye(4)
            if kind != "fixed":
                value = float(positions.get(name, 0))
                if not np.isfinite(value):
                    raise AgentError("invalid_joint_feedback", "Nonfinite joint position")
                if kind in ("revolute", "continuous"):
                    motion[:3, :3] = Rotation.from_rotvec(axis * value).as_matrix()
                elif kind == "prismatic":
                    motion[:3, 3] = axis * value
                else:
                    raise AgentError("unsupported_joint", kind)
            output[child] = output[parent] @ offset @ motion
        return output

    def tcp(self, positions, side, link_to_tcp):
        return self.forward(positions)[f"arm_{side}_link7"] @ transform(link_to_tcp)

    def inverse(self, target, positions, side, link_to_tcp, seed=None):
        goal, tcp = transform(target), transform(link_to_tcp)
        low, high = np.asarray(self.limits(side))
        q0 = np.asarray(seed if seed is not None else [positions[n] for n in self.names[side]], dtype=float)
        if q0.shape != (7,) or not np.isfinite(q0).all() or np.any(q0 < low) or np.any(q0 > high):
            raise AgentError("invalid_seed", "IK seed is outside URDF limits")
        def residual(q):
            values = dict(positions, **dict(zip(self.names[side], q)))
            actual = self.tcp(values, side, tcp)
            return np.r_[(actual[:3, 3] - goal[:3, 3]) * 10,
                         Rotation.from_matrix(goal[:3, :3] @ actual[:3, :3].T).as_rotvec(), (q-q0)*1e-5]
        result = least_squares(residual, q0, bounds=(low, high), max_nfev=150, ftol=1e-9, xtol=1e-9, gtol=1e-9)
        error = residual(result.x)
        if np.linalg.norm(error[:3]) > .01 or np.linalg.norm(error[3:6]) > .005:
            raise AgentError("ik_unreachable", "Position/orientation residual exceeded 1 mm / 0.005 rad")
        return result.x
