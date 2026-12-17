"""Feedback control for a simulated parallel jaw in the Panda OSC_POSE environment."""

from dataclasses import dataclass
import math

import numpy as np
from scipy.spatial.transform import Rotation

from gpt_g1.agent_contracts import AxisAlignment, MotionRequest
from sensing import Patch, View, measure


class Refusal(ValueError):
    """A request cannot be executed from the available measurements."""


class MotionStop(RuntimeError):
    """A dispatched episode stopped on observed error."""


@dataclass(frozen=True)
class Route:
    source: Patch
    grasp_z: float
    waypoints: tuple
    destination: Patch | None


def path_request(view, source_ref, path):
    """Convert image-relative axes to the Panda table frame at the same exposure."""
    # In agentview screen right is +world Y and away is -world X.
    origin = view.patches[source_ref].xy
    cursor = origin.copy()
    rules, moves = [], []
    for step, move in enumerate(path, 1):
        if "align" in move:
            ref = move["target_ref"]
            axis = move["align"]
            k = 1 if axis == "x" else 0
            dist = round(1000 * (view.patches[ref].xy[k] - cursor[k]))
            rules.append(AxisAlignment(step, axis, ref))
            delta = (dist, 0, 0) if k else (0, -dist, 0)
        else:
            scale = move["distance_mm"]
            unit = {
                "left": (-1, 0, 0),
                "right": (1, 0, 0),
                "image_up": (0, 1, 0),
                "image_down": (0, -1, 0),
                "lift": (0, 0, 1),
                "lower": (0, 0, -1),
            }
            delta = tuple(scale * d for d in unit[move["direction"]])
        moves.append(delta)
        cursor += np.array([-delta[1], delta[0]]) / 1000
    return MotionRequest(source_ref, f"view{view.frame.step}", tuple(moves), tuple(rules))


def plan(view: View, args):
    """Build a route from measured patches only. The caller owns reference expiry."""
    source = view.patches[args["source_ref"]]
    if source.width > 0.074 or source.clipped:
        raise Refusal("No complete top surface fitting the simulated gripper")
    # Leave a visible gripping band for low-profile items. Do not descend
    # below the simulated pad clearance or infer a buried bottom from RGB.
    grip = max(view.table + 0.014, min(view.table + 0.022, source.top - 0.003), source.top - 0.023)
    if source.top - grip < 0.002:
        raise Refusal("Insufficient height for a confident grasp")
    start = np.r_[source.xy, grip]
    destination = None
    if "path" in args:
        request = path_request(view, args["source_ref"], args["path"])
        displacements = np.array([[-dy, dx, dz] for dx, dy, dz in request.moves_mm]) / 1000
        points = start + displacements.cumsum(axis=0)
    else:
        destination = view.patches[args["target_ref"]]
        if destination is source:
            raise Refusal("Source and target must be distinct")
        xy = destination.xy.copy()
        offset = grip - view.table
        if args["relation"] == "inside":
            if destination.width < source.width + 0.015:
                raise Refusal("Insufficient measured opening")
            end_z = destination.top + offset + 0.018
        else:
            sign = {"left_of": -1, "right_of": 1}[args["relation"]]
            xy[1] += sign * ((destination.length + source.length) / 2 + 0.028)
            end_z = grip
        carry = max(p.top for p in view.patches.values()) + offset + 0.06
        points = [np.r_[source.xy, carry], np.r_[xy, carry], np.r_[xy, end_z]]
    if any(
        np.max(np.abs(p[:2])) > 0.40 or not view.table + 0.008 <= p[2] <= view.table + 0.43 for p in points
    ):
        raise Refusal("Route leaves the simulated work area")
    return Route(source, grip, tuple(points), destination)


def confirmed(view, selected):
    matches = [
        p
        for p in view.patches.values()
        if np.linalg.norm(selected.xy - p.xy) <= 0.008
        and abs(p.top - selected.top) <= 0.005
        and abs(p.width - selected.width) <= 0.008
        and abs(p.length - selected.length) <= 0.012
    ]
    return len(matches) == 1


class Servo:
    """No handle to a simulator, task, or reward. Feedback is xyz, xyzw, jaw width."""

    def __init__(self, state, advance, photo):
        self.feedback = state()
        self.advance = advance
        self.photo = photo
        self.marks = []

    def drive(self, target, yaw, close, phase, *, tolerance=0.003, limit=None, sustain=0):
        desired = Rotation.from_euler("z", yaw) * Rotation.from_euler("x", math.pi)
        settled = 0
        if limit is None:
            gap = np.max(np.abs(target - self.feedback[:3]))
            limit = min(76, max(32, math.ceil(gap / 0.009) + 14 + sustain))
        speed = 0.88 if close else 1.0
        if phase in ("descend", "close", "reclose", "open"):
            speed = 0.68
        for i in range(limit):
            err = target - self.feedback[:3]
            turn = (desired * Rotation.from_quat(self.feedback[3:7]).inv()).as_rotvec()
            if np.linalg.norm(err) < tolerance and np.linalg.norm(turn) < 0.055:
                if settled >= sustain:
                    break
                settled += 1
            else:
                settled = 0
            # Sim controller scales unit position and angle by .05 m / .5 rad.
            u = np.r_[
                np.clip(err * 24, -speed, speed), np.clip(turn * 2, -0.55, 0.55), 1.0 if close else -1.0
            ]
            self.feedback = self.advance(u, phase)
            if phase.startswith("waypoint_") and self.feedback[7] < 0.009:
                raise MotionStop("Contact lost in transport")
        self.marks.append(
            dict(
                phase=phase,
                target_m=target.tolist(),
                measured_m=self.feedback[:3].tolist(),
                jaw_mm=round(float(self.feedback[7]) * 1000, 2),
                residual_mm=round(float(np.linalg.norm(target - self.feedback[:3])) * 1000, 2),
            )
        )
        if np.linalg.norm(target - self.feedback[:3]) > tolerance + 0.003:
            raise MotionStop("Pose tracking error in " + phase)

    def run(self, route):
        home = self.feedback[:3].copy()
        yaw = route.source.yaw
        grasp = np.r_[route.source.xy, route.grasp_z]
        high = max(float(self.feedback[2]), route.source.top + 0.11, max(p[2] for p in route.waypoints))
        approach = np.r_[route.source.xy, high]
        end = route.waypoints[-1]
        inspect_pose = np.r_[end[:2], max(high, end[2] + 0.075)]
        if route.destination is not None:
            self.drive(inspect_pose, yaw, False, "inspect", tolerance=0.006, sustain=2)
            self.empty = self.photo("empty_wrist")
            # Looking into the receiver took time. A stale source measurement
            # must not start a descent, even if the originally selected ref exists.
            checked = measure(self.photo("pre_grasp"), 1)
            if not confirmed(checked, route.source):
                raise MotionStop("Source not re-observed at the selected pose")
        self.drive(approach, yaw, False, "approach", tolerance=0.006)
        self.drive(grasp, yaw, False, "descend", sustain=2)
        self.drive(grasp, yaw, True, "close", sustain=10, tolerance=0.006, limit=16)
        # A fully open jaw cannot establish contact on a much narrower patch.
        # If the table prevented closure, unload once within the measured body.
        adjustment = 0.0
        if (
            self.feedback[7] > 0.076
            and route.source.width < 0.064
            and route.source.top - grasp[2] >= 0.010
            and route.destination is not None
        ):
            adjustment = min(0.008, (route.source.top - grasp[2]) * 0.55)
            grasp[2] += adjustment
            self.drive(grasp, yaw, False, "unload", tolerance=0.002, sustain=3, limit=12)
            self.drive(grasp, yaw, True, "reclose", tolerance=0.005, sustain=11, limit=16)
        if not 0.009 <= self.feedback[7] <= 0.076:
            self.drive(grasp, yaw, False, "reopen", sustain=10, tolerance=0.007, limit=14)
            self.drive(approach, yaw, False, "withdraw", tolerance=0.007)
            raise MotionStop("No confirmed closure. No transport attempted")
        offset = np.array([0.0, 0.0, adjustment])
        end = end + offset
        for idx, point in enumerate(route.waypoints):
            self.drive(point + offset, yaw, True, f"waypoint_{idx + 1}", tolerance=0.005)
            if idx == 0:
                self.photo("transport")
        self.drive(end, yaw, False, "open", limit=16, sustain=10, tolerance=0.007)
        if self.feedback[7] < 0.066:
            raise MotionStop("Gripper failed to reopen")
        self.drive(inspect_pose, yaw, False, "withdraw", tolerance=0.006, sustain=2)
        # Move the open jaw out of the destination view, and let the object settle.
        self.wrist = self.photo("released_wrist")
        self.drive(np.r_[home[:2], high], 0.0, False, "clear", tolerance=0.009, sustain=4)
        self.marks.append({"phase": "released", "jaw_mm": round(float(self.feedback[7]) * 1000, 2)})
