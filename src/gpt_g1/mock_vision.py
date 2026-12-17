"""Registered synthetic tabletop observations. This module never opens a device."""
from __future__ import annotations

from collections import Counter, defaultdict, deque
from dataclasses import dataclass, replace
import math
import time
import uuid

import numpy as np

from .agent_contracts import AgentError, AxisAlignment, MotionRequest, SkillRequest, WorldState, fields, identifier
from .agent_motion import motion_points
from .agent_placement import placement_point
from .agent_policy import demo_intent, resolve_intent
from .g1_measure import MeasurementSession, Snapshot, _components, surface_extremes
from .g1_perception import CameraGeometry, deproject_depth_pixels
from .g1_surface import ViewPose


CAMERA = CameraGeometry(
    width=640, height=448, matrix=((600., 0., 320.), (0., 600., 224.), (0., 0., 1.)),
    distortion=(), base_from_camera=((1., 0., 0., .45), (0., -1., 0., .30),
                                     (0., 0., -1., .95), (0., 0., 0., 1.)),
    depth_scale_m=.001, calibration_id="mock_tabletop_v1", rgb_depth_registered=True,
    distortion_model="none",
)
BACKGROUND = (224, 224, 218)


@dataclass
class TabletopFrame(Snapshot):
    world: WorldState | None = None


def _surface_z(obj):
    return obj.position_m[2] + (-.5 if obj.kind == "container" else .5)*obj.size_m[2]


def _projection(obj):
    x, y = obj.position_m[:2]
    width, height = obj.size_m[:2]
    depth = .95 - _surface_z(obj)
    if not .1 <= depth <= .95:
        raise AgentError("outside_view", "Entity is outside the mock camera depth range")
    scale = 600/depth
    u, v = 320 + (x - .45)*scale, 224 - (y - .30)*scale
    edges = (u - scale*width/2, v - scale*height/2, u + scale*width/2, v + scale*height/2)
    box = [math.floor(round(edge, 8) + .5) for edge in edges]
    return box, round(depth*1000)


def _render(world, appearances):
    import cv2
    height, width = CAMERA.height, CAMERA.width
    rgb = np.full((height, width, 3), BACKGROUND, dtype=np.uint8)
    depth = np.full((height, width), 950, dtype=np.uint16)
    for obj in world.entities:
        color, shape = appearances[obj.entity_id]
        (left, top, right, bottom), value = _projection(obj)
        if not (0 < left < right < width and 0 < top < bottom < height):
            raise AgentError("outside_view", "Entire mock objects must be in the camera view")
        if color == BACKGROUND:
            raise AgentError("ambiguous_detection", "Object and background have identical colors")
        mask = np.zeros((height, width), np.uint8)
        if shape == "rectangle":
            mask[top:bottom, left:right] = 1
        else:
            cv2.ellipse(mask, ((left+right)//2, (top+bottom)//2),
                        ((right-left)//2, (bottom-top)//2), 0, 0, 360, 1, -1)
        front = (mask > 0) & (depth > value)
        rgb[front], depth[front] = color, value
    return rgb, depth


def _registered(frame, appearances):
    """Join visible components to synthetic tracks by calibrated 3D agreement."""
    rows = []
    for color in sorted({value[0] for value in appearances.values()}):
        components, total = _components(frame, [0, 0, CAMERA.width, CAMERA.height], color, 0, None)
        if total > len(components):
            raise AgentError("ambiguous_detection", "Too many registered tracks of one color")
        containers = []
        for candidate in components:
            if not candidate["metric_valid"]:
                raise AgentError("insufficient_depth", "Missing surface depth for a mock track")
            left, top, right, bottom = candidate["box_px"]
            if any(x0 <= left < right <= x1 and y0 <= top < bottom <= y1
                   and candidate["stream_depth_m"] == depth for (x0, y0, x1, y1), depth in containers):
                continue
            pixel = (np.array([[left + right, top + bottom]]) - 1)/2
            point = deproject_depth_pixels(pixel, np.array([candidate["stream_depth_m"]]), CAMERA)[0]
            xyz = np.asarray(CAMERA.base_from_camera) @ np.array([*point, 1.])
            matches = [
                obj for obj in frame.world.entities
                if appearances[obj.entity_id][0] == color and math.dist(
                    xyz[:3], (*obj.position_m[:2], _surface_z(obj))) <= .004
            ]
            if len(matches) != 1:
                raise AgentError("ambiguous_detection", "Visible surface has no unique registered mock track")
            obj = matches[0]
            expected, _ = _projection(obj)
            if max(abs(a-b) for a, b in zip(expected, candidate["box_px"])) > 2:
                raise AgentError("partial_surface", "The visible component does not cover the registered track")
            if obj.kind == "container":
                containers.append((candidate["box_px"], candidate["stream_depth_m"]))
            rows.append((obj, candidate))
    if len(rows) != len(frame.world.entities) or len({obj.entity_id for obj, _ in rows}) != len(rows):
        raise AgentError("ambiguous_detection", "Occluded or merged mock tracks, request a different layout")
    return sorted(rows, key=lambda row: sum(row[1]["box_px"][::2]))


def _similar(rows, index):
    obj, selected = rows[index]
    name = selected.get("color_hint")
    return [(other, candidate) for other, candidate in rows if obj.kind == other.kind and (
        (name is not None and name == candidate.get("color_hint")) or
        max(abs(a-b) for a, b in zip(selected["rgb"], candidate["rgb"])) <= 35)]


def _unique_match(alternatives, order):
    if len(alternatives) == 1:
        return alternatives[0][0].entity_id
    if order is None:
        return None
    measured = [dict(row, label=obj.entity_id) for obj, row in alternatives]
    return surface_extremes(measured).get(order)


def _require_unique(rows, entity_id, order):
    idx = next(i for i, (obj, _) in enumerate(rows) if obj.entity_id == entity_id)
    selected = _unique_match(_similar(rows, idx), order)
    if selected is None:
        raise AgentError("ambiguous_selection", "No unique match. Stop and ask the user to identify the object.")
    if selected != entity_id:
        raise AgentError("wrong_qualifier", "This reference conflicts with the requested spatial order.")


def _surface_points(frame, rows):
    """Use the same measured surface transform as the read-only RGB-D interface."""
    measured = [dict(candidate, label=obj.entity_id) for obj, candidate in rows]
    preview = frame.pose.preview(measured)
    if not preview["available"] or preview["basis"] != "simulation":
        raise AgentError("invalid_scene", "Expected a synthetic calibrated tabletop")
    return {surface["label"]: surface["point_m"] for surface in preview["surfaces"]}


class TabletopSession(MeasurementSession):
    """Only this simulated session can translate a view reference into a registered ID."""

    def __init__(self, runtime):
        from .agent_backend import MockBackend
        if runtime._native or not isinstance(runtime.backend, MockBackend) or not runtime.backend.vision:
            raise AgentError("unsupported_backend", "A visual mock session is required")
        self.runtime = runtime
        backend = runtime.backend
        CAMERA.validate()
        if len(backend.appearances) > 12:
            raise AgentError("invalid_scene", "Use up to twelve visible entities in the mock camera")
        self.mode = backend.vision
        self.appearances = backend.appearances
        self._mark_order = []
        self.bindings = {}
        self.latest = None
        super().__init__(backend, runtime.data_dir / "views", clock=time.monotonic)

    def _capture(self, camera):
        if camera != "head":
            raise AgentError("invalid_camera", "The tabletop simulator provides only head")
        world = self.runtime.backend.observe()
        rgb, depth = _render(world, self.appearances)
        sequence = world.source_sequence
        return TabletopFrame(camera, world.captured_monotonic_s, (sequence, sequence), CAMERA.calibration_id,
                             CAMERA, rgb, depth, pose=ViewPose("simulation", np.array(CAMERA.base_from_camera)),
                             world=world)

    def _order_marks(self, rows):
        """Keep letters on distinguishable appearances while issuing fresh action refs.

        Only the color words and roles already shown to the model affect ordering.
        Ties use current left-to-right order and still require a measured tie breaker.
        """
        keys = [(obj.kind, candidate["color_hint"]) for obj, candidate in rows]
        if Counter(keys) != Counter(self._mark_order):
            self._mark_order = keys
            return rows
        by_appearance = defaultdict(deque)
        for key, row in zip(keys, rows):
            by_appearance[key].append(row)
        return [by_appearance[key].popleft() for key in self._mark_order]

    def view(self, camera, queries=None, compare=False, support_box_px=None):
        view = super().view(camera, queries, compare, support_box_px)
        if view["stale"] and self.mode == "described":
            view.pop("simulated_surfaces_mm", None)
            view.pop("simulated_spans_mm", None)
            view.pop("simulated_vertical_order", None)
            view["graspable_comparison"] = {"available": False, "reason": "stale_frame"}
        return view

    def _publish(self, frame):
        from PIL import Image, ImageDraw, ImageFont
        self.bindings.clear()
        rows = _registered(frame, self.appearances)
        if self.mode == "described":
            rows = self._order_marks(rows)
        public = super()._publish(frame)
        token = uuid.uuid4().hex
        self.latest = public["frame_id"]
        objects = []
        graspables = []
        available = {"source_refs": [], "inside_refs": [], "landmark_refs": []}
        image = Image.fromarray(frame.rgb.copy())
        draw = ImageDraw.Draw(image)
        font = ImageFont.load_default(size=17)
        for index, (obj, candidate) in enumerate(rows):
            letter = chr(65 + index)
            ref = letter + "-" + token
            self.bindings[ref] = obj.entity_id
            box = candidate["box_px"]
            x, y = (box[0]+box[2])//2, (box[1]+box[3])//2
            draw.rounded_rectangle((x-10, y-12, x+10, y+12), radius=4, fill="white", outline="black")
            draw.text((x, y), letter, font=font, anchor="mm", fill="black")
            row = {"ref": ref, "role": obj.kind, "box_px": box}
            alternatives = _similar(rows, index)
            if len(alternatives) > 1:
                row["similar_color_count"] = len(alternatives)
            if self.mode == "described":
                row["color_hint"] = candidate["color_hint"]
                if obj.guide:
                    center = obj.position_m["xy".index(obj.guide.axis)]
                    lo, hi = obj.guide.limits_m
                    row["registered_guide"] = {
                        "axis": obj.guide.axis,
                        "range_from_here_mm": [math.ceil((lo-center)*1000 - 1e-6),
                                               math.floor((hi-center)*1000 + 1e-6)],
                    }
                source_order, target_order = self.backend.selection_orders
                source = obj.kind == "graspable"
                landmark = _unique_match(alternatives, target_order)
                primary = _unique_match(alternatives, source_order) if source else landmark
                if primary is None:
                    row["needs_choice"] = True
                if source and primary == obj.entity_id:
                    available["source_refs"].append(ref)
                if landmark == obj.entity_id:
                    available["landmark_refs"].append(ref)
                    if obj.kind == "container":
                        available["inside_refs"].append(ref)
            if obj.kind == "graspable":
                graspables.append(dict(candidate, label=ref))
            if self.mode == "rgbd":
                row.update(surface_xyz_mm=[round(n*1000) for n in candidate["surface_median_m"]],
                           visible_span_mm=[round(n*1000) for n in candidate["visible_span_p90_m"]])
            objects.append(row)
        if self.mode in ("ranked", "described"):
            public["graspable_comparison"] = surface_extremes(graspables)
        if self.mode == "described" and any("similar_color_count" in row for row in objects):
            public["selection"] = available
        if self.mode == "described":
            points = _surface_points(frame, rows)
            public["simulated_surfaces_mm"] = {
                ref: [round(x*1000) for x in points[key]] for ref, key in self.bindings.items()}
            # The overhead calibration maps camera X/Y to base X/-Y, preserving spans.
            public["simulated_spans_mm"] = {
                ref: [round(x*1000) for x in row["visible_span_p90_m"][:2]]
                for ref, (_, row) in zip(self.bindings, rows, strict=True)}
            if public["graspable_comparison"]["available"]:
                # Only compare graspables. A visible container floor is not a movable top.
                public["simulated_vertical_order"] = frame.pose.preview(graspables)["vertical_order"]
        annotated = self.directory / (self.latest + "_labels.png")
        image.save(annotated, compress_level=1)
        return dict(public, labeled_artifact=str(annotated.resolve()), objects=objects,
                    simulation_only=True, observation_mode=self.mode)

    def _recheck(self, *refs):
        for key in refs:
            if identifier(key, "reference") not in self.bindings:
                raise AgentError("unknown_reference", "Use references from the most recent view")
        previous = self._frame(self.latest)
        self.backend.before_visual_prepare()
        current = self._capture("head")
        if (previous.world.binding() != current.world.binding()
                or not np.array_equal(previous.rgb, current.rgb)
                or not np.array_equal(previous.depth, current.depth)):
            self.bindings.clear()
            raise AgentError("stale_scene", "Scene changed. Call look again and select new refs before retrying.")
        rows = _registered(current, self.appearances)
        source_order, target_order = self.backend.selection_orders
        for i, ref in enumerate(refs):
            _require_unique(rows, self.bindings[ref], source_order if i == 0 else target_order)
        observation = self.runtime.observe_scene(expected_binding=current.world.binding())
        return current, rows, observation

    @staticmethod
    def _check_visible(obj, position):
        box, _ = _projection(replace(obj, position_m=position))
        if not (0 < box[0] < box[2] < CAMERA.width and 0 < box[1] < box[3] < CAMERA.height):
            raise AgentError("outside_view", "Destination would leave the mock workspace")

    def prepare_motion(self, source_ref, moves_mm):
        if self.mode != "described":
            raise AgentError("unsupported_backend", "Use a described tabletop simulation")
        if not isinstance(moves_mm, list) or not 1 <= len(moves_mm) <= 8:
            raise AgentError("invalid_path", "Use 1 to 8 moves")
        landmarks = []
        for move in moves_mm:
            if isinstance(move, dict):
                fields(move, {"align", "target_ref"})
                if move["align"] not in ("x", "y") or move["target_ref"] == source_ref:
                    raise AgentError("invalid_path", "Align x or y to a different visible reference")
                landmarks.append(move["target_ref"])
            elif not isinstance(move, list) or len(move) != 3 or not all(type(d) is int for d in move):
                raise AgentError("invalid_path", "Use integer [dx,dy,dz] moves or a measured alignment")
        frame, rows, observation = self._recheck(source_ref, *landmarks)
        world = frame.world
        source = self.bindings[source_ref]
        points = _surface_points(frame, rows) if landmarks else {}
        deltas = []
        alignments = []
        for step, move in enumerate(moves_mm, 1):
            if isinstance(move, dict):
                axis = "xy".index(move["align"])
                target = self.bindings[move["target_ref"]]
                alignments.append(AxisAlignment(step, move["align"], target))
                offset = round(1000*(points[target][axis] - points[source][axis]))
                move = [0, 0, 0]
                move[axis] = offset - sum(d[axis] for d in deltas)
            deltas.append(tuple(move))
        request = MotionRequest(source, observation["observation_id"], tuple(deltas), tuple(alignments))
        obj = world.entity(request.object_id)
        for point in motion_points(world, request)[1:]:
            self._check_visible(obj, point)
        return self.runtime.prepare_motion(request)

    def prepare(self, source_ref, target_ref, relation):
        frame, _, observation = self._recheck(source_ref, target_ref)
        world = frame.world
        intent = dict(demo_intent(), object_id=self.bindings[source_ref],
                      target_id=self.bindings[target_ref], relation=relation)
        payload = resolve_intent(intent, observation)
        request = SkillRequest.from_dict(payload)
        obj = world.entity(request.object_id)
        point = placement_point(world, request)
        if math.dist(obj.position_m, point) <= 1e-6:
            raise AgentError("already_satisfied", "Object already at this destination. Skip this step. No motion sent.")
        self._check_visible(obj, point)
        return self.runtime.prepare_skill(payload)
