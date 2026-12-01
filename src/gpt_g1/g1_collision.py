"""Conservative whole-URDF primitive bounds and bounded joint-path search.

Bounding spheres intentionally permit false positives. Meshes, omitted tool
geometry or incomplete scenes remain explicit unknowns, never free space.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import xml.etree.ElementTree as ET

import numpy as np

from .agent_contracts import AgentError
from .g1_kinematics import origin, transform


@dataclass(frozen=True)
class Sphere:
    link: str
    center: tuple
    radius: float


class CollisionChecker:
    def __init__(self, kinematics, srdf=None):
        self.kinematics = kinematics
        self.shapes, self.missing_geometry = [], []
        self.disabled = set()
        for joint in kinematics.joints:
            self.disabled.add(frozenset((joint.find("parent").get("link"), joint.find("child").get("link"))))
        link_names = {node.get("name") for node in kinematics.root.findall("link")}
        self.unresolved_srdf_pairs = []
        if srdf:
            for pair in ET.parse(srdf).getroot().findall("disable_collisions"):
                links = (pair.get("link1"), pair.get("link2"))
                if set(links) <= link_names:
                    self.disabled.add(frozenset(links))
                else:
                    self.unresolved_srdf_pairs.append(links)
        for link in kinematics.root.findall("link"):
            for collision in link.findall("collision"):
                geometry = collision.find("geometry")[0]
                if geometry.tag == "sphere":
                    radius = float(geometry.get("radius"))
                elif geometry.tag == "cylinder":
                    radius = math.hypot(float(geometry.get("radius")), float(geometry.get("length"))/2)
                elif geometry.tag == "box":
                    radius = np.linalg.norm(np.fromstring(geometry.get("size"), sep=" "))/2
                else:
                    self.missing_geometry.append(link.get("name"))
                    continue
                self.shapes.append((link.get("name"), origin(collision.find("origin")), float(radius)))

    def check(self, positions, *, obstacles=(), attached=(), margin_m=.01, scene_complete=False, installed_tool_complete=False):
        if not math.isfinite(margin_m) or margin_m < 0:
            raise AgentError("invalid_collision_geometry", "Nonnegative finite margin required")
        transforms = self.kinematics.forward(positions)
        spheres = [Sphere(link, tuple((transforms[link] @ local)[:3, 3]), radius)
                   for link, local, radius in self.shapes]
        for item in attached:
            link, local, radius = item
            if link not in transforms or not math.isfinite(radius) or radius <= 0:
                raise AgentError("invalid_collision_geometry", "Invalid attached tool/object bound")
            spheres.append(Sphere(link, tuple((transforms[link] @ transform(local))[:3, 3]), radius))
        collisions = []
        if spheres:
            centers, radii = np.array([s.center for s in spheres]), np.array([s.radius for s in spheres])
            distances = np.linalg.norm(centers[:, None]-centers[None, :], axis=2)-radii[:, None]-radii[None, :]
            first_indices, second_indices = np.where(np.triu(distances < margin_m, k=1))
            for i, j in zip(first_indices, second_indices):
                first, second = spheres[i], spheres[j]
                if first.link != second.link and frozenset((first.link, second.link)) not in self.disabled:
                    collisions.append({"pair": [first.link, second.link], "lower_clearance_bound_m": float(distances[i, j])})
            for name, low, high in obstacles:
                low, high = np.asarray(low, float), np.asarray(high, float)
                if low.shape != (3,) or high.shape != (3,) or not np.isfinite([low, high]).all() or np.any(low >= high):
                    raise AgentError("invalid_collision_geometry", "Invalid obstacle AABB")
                separation = np.linalg.norm(centers-np.clip(centers, low, high), axis=1)-radii
                for i in np.flatnonzero(separation < margin_m):
                    collisions.append({"pair": [spheres[i].link, name], "lower_clearance_bound_m": float(separation[i])})
        return {"collision_free_under_bounds": not collisions and not self.missing_geometry,
                "collisions": collisions, "missing_geometry": self.missing_geometry,
                "unresolved_srdf_pairs": self.unresolved_srdf_pairs,
                "scene_complete": bool(scene_complete), "installed_tool_complete": bool(installed_tool_complete),
                "conservative_bounds": True, "hardware_verified": False}

    def path_check(self, path, fixed_positions, side, **kwargs):
        # Endpoints alone cannot establish a collision-free path. Sampling is
        # explicit here; this is not a continuous collision certificate.
        count = max(2, math.ceil(path.duration_s/.05)+1)
        failures = []
        for i in range(count):
            q = path.sample(path.duration_s*i/(count-1))
            positions = dict(fixed_positions, **dict(zip(self.kinematics.names[side], q)))
            report = self.check(positions, **kwargs)
            if not report["collision_free_under_bounds"]:
                failures.append({"sample": i, "collisions": report["collisions"]})
                break
        return {"sampled_collision_free": not failures, "sample_count_checked": i+1, "planned_sample_count": count,
                "failures": failures, "continuous_collision_certified": False, "hardware_verified": False}


def search_joint_path(start, goal, lower, upper, edge_is_free, *, iterations=500, step_rad=.1, seed=0):
    """Bounded RRT with goal bias; the caller owns edge collision checking."""
    start, goal, low, high = map(lambda x: np.asarray(x, float), (start, goal, lower, upper))
    if (start.shape != goal.shape or low.shape != goal.shape or high.shape != goal.shape
            or not np.isfinite([start, goal, low, high]).all() or np.any(low >= high)
            or np.any(start < low) or np.any(start > high) or np.any(goal < low) or np.any(goal > high)
            or not math.isfinite(step_rad) or step_rad <= 0 or type(iterations) is not int or not 0 <= iterations <= 10000):
        raise AgentError("invalid_path", "Invalid joint-space search bounds")
    if edge_is_free(start, goal):
        return [start.tolist(), goal.tolist()]
    rng, nodes, parents = np.random.default_rng(seed), [start], [-1]
    for _ in range(iterations):
        sample = goal if rng.random() < .25 else rng.uniform(low, high)
        index = int(np.argmin([np.linalg.norm(q-sample) for q in nodes]))
        delta = sample-nodes[index]
        distance = np.linalg.norm(delta)
        if distance < 1e-12:
            continue
        candidate = nodes[index] + delta * min(1, step_rad/distance)
        if not edge_is_free(nodes[index], candidate):
            continue
        nodes.append(candidate); parents.append(index)
        if edge_is_free(candidate, goal):
            path, index = [goal], len(nodes)-1
            while index >= 0:
                path.append(nodes[index]); index = parents[index]
            return [q.tolist() for q in reversed(path)]
    raise AgentError("path_not_found", "No path found within the search budget")
