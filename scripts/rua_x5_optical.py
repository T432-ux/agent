"""Offline optical checks against the published X5 visual meshes.

Load only the digest-checked visual resources in this release. Use URDF joints
and a local perspective depth buffer rather than the policy link approximation.
"""

from dataclasses import dataclass
import itertools
import json
import math
import struct
from xml.etree import ElementTree

import numpy as np
from scipy.spatial.transform import Rotation
from numba import njit

from rua_dojo.vision import EYE, AXES, F, CENTRE, CORNERS, edges
from rua_dojo.arm import rz
from rua_dojo.fetch_assets import valid


def stl(data):
    n = struct.unpack_from("<I", data, 80)[0]
    assert len(data) == 84 + 50 * n
    return np.ndarray(
        (n, 3, 3), "<f4", buffer=data, offset=96, strides=(50, 12, 4)
    ).copy()


def glb(data):
    magic, version, length, size, kind = struct.unpack_from("<4sIII4s", data)
    assert (magic, version, length, kind) == (b"glTF", 2, len(data), b"JSON")
    desc = json.loads(data[20 : 20 + size])
    assert data[24 + size : 28 + size] == b"BIN\x00"

    def read(index):
        a = desc["accessors"][index]
        v = desc["bufferViews"][a["bufferView"]]
        assert v["buffer"] == 0 and "sparse" not in a
        width = {"SCALAR": 1, "VEC3": 3}[a["type"]]
        t = np.dtype({5123: "<u2", 5125: "<u4", 5126: "<f4"}[a["componentType"]])
        step = v.get("byteStride", width * t.itemsize)
        start = 28 + size + v.get("byteOffset", 0) + a.get("byteOffset", 0)
        return np.ndarray(
            (a["count"], width),
            t,
            buffer=data,
            offset=start,
            strides=(step, t.itemsize),
        )

    parts = []
    for n in desc["scenes"][desc.get("scene", 0)]["nodes"]:
        node = desc["nodes"][n]
        if "mesh" not in node:
            assert "camera" in node and "children" not in node
            continue
        assert node.keys() <= {"mesh", "name"}
        for prim in desc["meshes"][node["mesh"]]["primitives"]:
            assert prim.get("mode", 4) == 4
            coords = read(prim["attributes"]["POSITION"])
            tri = read(prim["indices"]).reshape(-1, 3)
            parts.append(coords[tri])
    return np.concatenate(parts)


def vector(element, attr="xyz"):
    xyz = np.fromstring(element.get(attr), sep=" ")
    assert xyz.shape == (3,) and np.isfinite(xyz).all()
    return xyz


def pose(node):
    origin = node.find("origin")
    return vector(origin), Rotation.from_euler("xyz", vector(origin, "rpy")).as_matrix()


@dataclass
class Mesh:
    triangles: np.ndarray
    corners: np.ndarray

    @classmethod
    def create(cls, triangles):
        pts = triangles.reshape(-1, 3)
        low, high = pts.min(axis=0), pts.max(axis=0)
        assert np.isfinite(pts).all() and np.max(np.abs(pts)) < 0.6
        return cls(
            np.ascontiguousarray(triangles, np.float32),
            np.array(list(itertools.product(*zip(low, high, strict=True)))),
        )


class MeshArm:
    def __init__(self, root, assets):
        def load(path):
            rel = "Assets/Robots/x5/" + path
            p = root / rel
            if not valid(p, assets[rel]):
                raise ValueError("Unverified robot geometry")
            return p.read_bytes()

        robot = ElementTree.fromstring(load("X5A.urdf"))
        self.links = {}
        self.joints = []
        for link in robot.findall("link"):
            visual = link.find("visual")
            assert len(link.findall("visual")) == 1
            xyz, rot = pose(visual)
            path = visual.find("geometry/mesh").get("filename")
            assert path.startswith("meshes/") and ".." not in path
            vertices = (stl if path.endswith(".STL") else glb)(load(path))
            self.links[link.get("name")] = Mesh.create(vertices @ rot.T + xyz)
        for j in robot.findall("joint"):
            parent, child = [j.find(key).get("link") for key in ("parent", "child")]
            joint_type = j.get("type")
            axis = vector(j.find("axis")) if joint_type != "fixed" else None
            self.joints.append(
                (parent, child, j.get("name"), joint_type, *pose(j), axis)
            )
        assert len(self.links) == 11 and len(self.joints) == 10

    def transforms(self, arm, joints, opening):
        q = {f"joint{i + 1}": v for i, v in enumerate([*joints, opening, opening])}
        out = {"base_link": (arm.base, rz(arm.yaw))}
        for parent, child, name, kind, offset, orientation, axis in self.joints:
            centre, rot = out[parent]
            origin = centre + rot @ offset
            joint = rot @ orientation
            if kind == "revolute":
                joint = joint @ Rotation.from_rotvec(axis * q[name]).as_matrix()
            elif kind == "prismatic":
                origin = origin + joint @ (axis * q[name])
            else:
                assert kind == "fixed"
            out[child] = (origin, joint)
        x, r = arm.fk(joints)
        assert np.allclose(out["link6"][0], x, atol=1.0e-7)
        assert np.allclose(out["link6"][1], r, atol=1.0e-7)
        return out


@njit
def raster(triangles, rotation, translation, depth, focal, cx, cy):
    """Two-sided triangles. Interpolate inverse camera depth at pixel centres."""
    height, width = depth.shape
    x = np.empty(3)
    y = np.empty(3)
    d = np.empty(3)
    for tri in triangles:
        for i in range(3):
            a, b, c = tri[i]
            z = (
                a * rotation[0, 2]
                + b * rotation[1, 2]
                + c * rotation[2, 2]
                + translation[2]
            )
            if z <= 0.005:
                raise ValueError("Triangle crosses camera near plane")
            d[i] = 1 / z
            x[i] = cx + focal * d[i] * (
                a * rotation[0, 0]
                + b * rotation[1, 0]
                + c * rotation[2, 0]
                + translation[0]
            )
            y[i] = cy + focal * d[i] * (
                a * rotation[0, 1]
                + b * rotation[1, 1]
                + c * rotation[2, 1]
                + translation[1]
            )
        lo = max(0, math.ceil(min(x[0], x[1], x[2])))
        hi = min(width - 1, math.floor(max(x[0], x[1], x[2])))
        if lo > hi:
            continue
        top = max(0, math.ceil(min(y[0], y[1], y[2])))
        bottom = min(height - 1, math.floor(max(y[0], y[1], y[2])))
        if top > bottom:
            continue
        x1, x2 = x[1] - x[0], x[2] - x[0]
        y1, y2 = y[1] - y[0], y[2] - y[0]
        denom = x1 * y2 - x2 * y1
        if abs(denom) < 1.0e-10:
            continue
        for v in range(top, bottom + 1):
            for u in range(lo, hi + 1):
                a = ((u - x[0]) * y2 - (v - y[0]) * x2) / denom
                b = (x1 * (v - y[0]) - y1 * (u - x[0])) / denom
                if min(a, b, 1 - a - b) >= -1.0e-9:
                    z = (1 - a - b) * d[0] + a * d[1] + b * d[2]
                    depth[v, u] = max(depth[v, u], z)


def box():
    """Triangulate the six faces using the bit order of the calibrated corners."""
    triangles = []
    for first, second, third in [(4, 2, 1), (2, 4, 1), (1, 2, 4)]:
        for root in (0, first):
            triangles.extend(
                [
                    [root, root + second, root + third],
                    [root + second, root + second + third, root + third],
                ]
            )
    return np.array(triangles)


class Footprint:
    def __init__(self, support, floor):
        size = np.array([support.width, support.width, support.height])
        offset = np.r_[support.xy, floor - support.height]
        rotation = rz(support.yaw)
        points = (CORNERS * size) @ rotation.T + offset
        verts = edges(
            [*support.xy, support.width, support.height, support.yaw], offset[-1]
        )
        left, top = np.floor(verts.min(axis=0)).astype(int)
        right, bottom = np.ceil(verts.max(axis=0)).astype(int)
        assert 0 <= left < right < 640 and 0 <= top < bottom < 480
        self.depth = np.zeros((bottom - top + 1, right - left + 1))
        self.cx, self.cy = CENTRE - [left, top]
        # Pixel (i,j) spans [i,i+1) x [j,j+1).
        self.cx -= 0.5
        self.cy -= 0.5
        raster(
            points[box()].astype(np.float32),
            AXES,
            -EYE @ AXES,
            self.depth,
            F,
            self.cx,
            self.cy,
        )
        self.area = int(np.count_nonzero(self.depth))
        assert self.area > 0

    def visible(self, robot, arm, q, opening):
        mask = np.zeros_like(self.depth)
        for name, (origin, rot) in robot.transforms(arm, q, opening).items():
            mesh = robot.links[name]
            r = rot.T @ AXES
            offset = (origin - EYE) @ AXES
            bounds = mesh.corners @ r + offset
            if np.min(bounds[:, 2]) > 0.005:
                xy = bounds[:, :2] * F / bounds[:, 2:] + [self.cx, self.cy]
                if (xy.max(0) < 0).any() or (xy.min(0) >= mask.shape[::-1]).any():
                    continue
            raster(mesh.triangles, r, offset, mask, F, self.cx, self.cy)
        return int(np.count_nonzero((self.depth > 0) & (mask < self.depth)))
