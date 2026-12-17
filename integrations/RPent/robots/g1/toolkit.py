# Copyright 2026 The RPent Authors.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Typed task tools: RPent plans tasks; the G1 service owns all action phases."""

from __future__ import annotations

import base64
import hashlib
import math
import threading
import time
import uuid
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from rpent.dashboard.events import DashboardEventSink
from rpent.memory import MemoryManager
from rpent.session.base import EnvState
from rpent.tools.base import ToolResult, iter_tools, tool
from rpent.tools.toolkit import Toolkit

from .metrics import episode_timing, tool_span


class _Move(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    direction: Literal["right", "left", "image_up", "image_down", "lift", "lower"]
    distance_mm: int = Field(ge=1, le=300)

    def delta(self) -> list[int]:
        axis, sign = {
            "right": (0, 1),
            "left": (0, -1),
            "image_up": (1, 1),
            "image_down": (1, -1),
            "lift": (2, 1),
            "lower": (2, -1),
        }[self.direction]
        xyz = [0, 0, 0]
        xyz[axis] = sign * self.distance_mm
        return xyz


class _Alignment(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    align: Literal["x", "y"]
    target_ref: str


class _Query(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    label: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,128}$")
    point_px: list[int] | None = Field(default=None, min_length=2, max_length=2)
    rgb: list[int] | None = Field(default=None, min_length=3, max_length=3)
    reference_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_.-]{1,128}$")
    box_px: list[int] | None = Field(default=None, min_length=4, max_length=4)
    tolerance: int | None = Field(default=None, ge=0, le=80)


class _Region(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    label: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,128}$")
    box_px: list[int] = Field(min_length=4, max_length=4)


class _Segment(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    label: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,128}$")
    prompt: str | None = Field(default=None, min_length=1, max_length=160)
    point_px: list[int] | None = Field(default=None, min_length=2, max_length=2)


RGBD_TOOLS = {"get_rgbd_view", "find_object", "measure_rgbd", "refine_object"}
_COLOR_WORDS = frozenset(
    "black white gray brown red orange yellow green cyan blue purple pink".split()
)


def _motion_caption(
    objects: list[dict[str, Any]], vertical: dict[str, Any] | None
) -> str:
    """Restate only public, current affordances after the image, without selecting a task."""
    parts = []
    for row in objects:
        if not row["ref"] or row["role"] != "graspable":
            continue
        note = f"{row['color_hint']} {row['ref']}"
        if "guide_max_mm" in row:
            limits = ", ".join(
                f"{direction} up to {amount} mm"
                for direction, amount in row["guide_max_mm"].items()
            )
            note += f" ({limits} only)"
        parts.append(note)
    height = ""
    if vertical:
        for key, adjective in (
            ("highest_surface", "highest"),
            ("lowest_surface", "lowest"),
        ):
            if vertical[key]:
                height += f"The {adjective} top surface belongs to {vertical[key]}. "
            else:
                height += f"There is no unique selectable {adjective} top surface. "
    return (
        "Tabletop observation. Movable objects in this view include "
        + ", ".join(parts)
        + ". "
        + height
        + "Before acting, check the requested object and travel. If absent or beyond a limit, "
        "call finish with status stuck without attempting motion. Otherwise use the current refs."
    )


@dataclass(frozen=True)
class _RejectedMotion:
    """The model's unexecuted path, used only for a same-frame obstruction warning."""

    source_ref: str
    path: list[_Move | _Alignment]
    descriptions: dict[str, str]

    def obstruction(
        self, objects: list[dict[str, Any]], spans: dict[str, list[int]]
    ) -> dict[str, Any] | None:
        """Check visible tops if the same public roles are still unique.

        This never repairs a plan, returns replacement arguments or grants
        clearance. The independent swept-volume check still owns dispatch.
        """

        def unique(ref: str) -> dict[str, Any] | None:
            label = self.descriptions.get(ref)
            matches = [
                row for row in objects if f"{row['color_hint']} {row['role']}" == label
            ]
            if len(matches) == 1 and matches[0]["ref"] in spans:
                return matches[0]
            return None

        source = unique(self.source_ref)
        if not source:
            return None
        start = source["surface_base_mm"]
        for step, move in enumerate(self.path, 1):
            if isinstance(move, _Alignment):
                target = unique(move.target_ref)
                if not target:
                    return None
                axis = "xy".index(move.align)
                end = start.copy()
                end[axis] = target["surface_base_mm"][axis]
            else:
                delta = move.delta()
                if delta[2]:
                    return None
                axis = 0 if delta[0] else 1
                end = [p + d for p, d in zip(start, delta)]
            cross = 1 - axis
            for obj in objects:
                ref = obj["ref"]
                if obj is source or obj["role"] != "graspable" or ref not in spans:
                    continue
                center = obj["surface_base_mm"]
                if abs(center[2] - start[2]) > 2:
                    continue
                width = (spans[source["ref"]][cross] + spans[ref][cross]) / 2
                lo, hi = sorted((start[axis], end[axis]))
                if (
                    lo < center[axis] < hi
                    and abs(center[cross] - start[cross]) + 2 < width
                ):
                    return {"segment": step, "axis": "xy"[axis], "obstacle_ref": ref}
            start = end
        return None


def _selection_caption(
    selection: dict[str, list[str]], objects: list[dict[str, Any]]
) -> str | None:
    """Explain eligibility from the current view without reading the task or goal."""
    messages = []
    for kind, refs, noun in (
        ("graspable", "source_refs", "piece"),
        ("container", "inside_refs", "container"),
    ):
        blocked = [r for r in objects if r["role"] == kind and r.get("needs_choice")]
        if not blocked:
            continue
        # Only measured palette labels may enter a caption. Never echo scene IDs or prompts.
        colors = {row.get("color_hint") for row in blocked}
        color = next(iter(colors)) if len(colors) == 1 else None
        label = f"{color} {noun}" if color in _COLOR_WORDS else noun
        if not selection[refs]:
            decision = "Call" if kind == "graspable" else "For an inside task, call"
        elif color in _COLOR_WORDS:
            role = "source" if kind == "graspable" else "destination"
            decision = f"If the requested {role} is the {label}, call"
        else:
            decision = f"If the requested {noun} is one of these, call"
        messages.append(
            f"Multiple {label}s match. {decision} finish with status stuck "
            f'and ask the user "Which {label} do you mean?"'
        )
    return "Tabletop observation. " + " ".join(messages) if messages else None


@tool(name="place_object", exclude=("toolkit",))
def _place_from_sequence(
    toolkit: G1Toolkit,
    source_ref: str,
    target_ref: str,
    relations: Annotated[
        list[Literal["inside", "left_of", "right_of"]],
        Field(min_length=1, max_length=4),
    ],
) -> ToolResult:
    """Execute just the next transfer. The first accepted plan fixes the order.

    Args:
        source_ref: Current full ref of the object for the next step.
        target_ref: Current full ref of its landmark or destination container.
        relations: All requested relations in order, including completed and future steps. Repeat unchanged.
    """
    return toolkit._place_one(source_ref, target_ref, relations)


class G1Toolkit(Toolkit):
    def __init__(
        self,
        *,
        client: Any,
        output_dir: Path,
        dashboard_events: DashboardEventSink,
        memory: MemoryManager,
        rgbd: bool = False,
        mock_vision: str | None = None,
        mock_instruction: str | None = None,
        mock_transfers: int | Literal["auto", "stepwise", "compose"] = 1,
        mock_initial_view: bool = False,
        mock_refresh: bool = False,
        run_id: str | None = None,
        tool_image_budget: int | None = None,
        sam3: Any | None = None,
    ):
        opened = time.perf_counter()
        self.mock_vision = mock_vision
        self._mock_instruction = mock_instruction
        self.allow_image_lookup = mock_vision is None
        if type(mock_initial_view) is not bool or (
            mock_initial_view and not mock_vision
        ):
            raise ValueError("Initial view requires a visual mock session")
        self.initial_observation_tool = "look" if mock_initial_view else None
        super().__init__(
            dashboard_events=dashboard_events, state=EnvState(output_dir), memory=memory
        )
        self.client = client
        self.infer_transfers = mock_transfers == "auto"
        self.compose = mock_transfers == "compose"
        if self.compose and mock_vision != "described":
            raise ValueError("Composition requires the described visual mock")
        self.stepwise = mock_transfers in ("stepwise", "compose")
        self._unresolved_placement = False
        if (
            not (self.infer_transfers or self.stepwise)
            and (type(mock_transfers) is not int or not 1 <= mock_transfers <= 4)
        ) or (mock_transfers != 1 and not mock_vision):
            raise ValueError(
                "Multiple transfers require an explicit visual mock session"
            )
        # In stepwise mode this is a hard execution limit, never a target count.
        self.mock_transfers = mock_transfers if isinstance(mock_transfers, int) else 4
        if type(mock_refresh) is not bool or (mock_refresh and not mock_vision):
            raise ValueError("Automatic refresh requires a visual mock session")
        self.mock_refresh = mock_refresh
        self.completed_transfers = 0
        if mock_vision is not None and (
            mock_vision not in ("image", "rgbd", "ranked", "described")
            or client.ready["validation_scope"] != "simulation_only"
            or rgbd
            or sam3 is not None
        ):
            raise ValueError("A visual fixture requires a simulation-only G1 service")
        self._visual_refs: dict[str, str] = {}
        self._last_roles: tuple[Any, ...] | None = None
        self._current_descriptions: dict[str, str] = {}
        self._visual_conflict: dict[str, Any] | None = None
        self._one_grasp: dict[str, Any] | None = None
        self._straight_axis: str | None = None
        self._placement_only = False
        self._show_vertical_order = True
        if self.compose and self._mock_instruction:
            from gpt_g1.agent_policy import (
                placement_without_path,
                requests_vertical_order,
                single_grasp_requirements,
                straight_alignment_axis,
            )

            self._show_vertical_order = requests_vertical_order(self._mock_instruction)
            self._one_grasp = single_grasp_requirements(self._mock_instruction)
            self._straight_axis = straight_alignment_axis(self._mock_instruction)
            self._placement_only = placement_without_path(self._mock_instruction)
            if self._one_grasp or self._straight_axis:
                self.mock_transfers = 1
        self._verified_actions: list[dict[str, Any]] = []
        self._ambiguous_marks: set[str] = set()
        self._look_index = 0
        if tool_image_budget is not None and (
            type(tool_image_budget) is not int or tool_image_budget < 1
        ):
            raise ValueError("tool_image_budget must be a positive integer")
        self.tool_image_budget = tool_image_budget
        self._sam3 = sam3
        self._views: dict[str, tuple[bytes, list[int]]] = {}
        self._views_lock = threading.Lock()
        self.trace: dict[str, Any] = {
            "schema_version": "g1-trace-v1",
            "opened_s": opened,
            "scope": (getattr(client, "ready", None) or {}).get("validation_scope"),
            "run_id": run_id or uuid.uuid4().hex,
            "tools": [],
            "planning_s": [],
            "refreshes": [],
            "executions": [],
        }
        self.last_task: dict[str, Any] | None = None
        self.observation_reference: dict[str, Any] | None = None
        for declaration in iter_tools(self):
            if self.mock_vision:
                if declaration.name not in {"look", "place_object", "finish"} and not (
                    self.compose and declaration.name == "act"
                ):
                    continue
                if declaration.name == "place_object" and self.infer_transfers:
                    declaration = _place_from_sequence.with_handler(
                        partial(_place_from_sequence, self)
                    )
            elif declaration.name in {"look", "place_object", "act"}:
                continue
            if declaration.name in RGBD_TOOLS and not rgbd:
                continue
            if declaration.name == "segment_object" and (not rgbd or sam3 is None):
                continue
            self.add_tool(declaration, replace=declaration.name == "finish")

    def _register_common_tools(self) -> None:
        if self.mock_vision:
            self.memory.check_layout()
        else:
            super()._register_common_tools()

    def execute_tool(self, name: str, input_dict: dict[str, Any]) -> ToolResult:
        """Measure planner-visible calls, including validation and scheduler waits."""
        started = time.perf_counter()
        result = super().execute_tool(name, input_dict)
        if name in ("place_object", "act") and (self.stepwise or self.infer_transfers):
            # An earlier successful step cannot cover a later rejected request.
            self._unresolved_placement = result.is_error or not result.data.get(
                "motion_verified" if name == "act" else "placement_verified"
            )
        span = tool_span(name, started, result)
        if self.compose and result.images:
            span["image_sha256"] = [
                hashlib.sha256(data).hexdigest() for data in result.images
            ]
            if result.image_caption:
                # The API transcript stores only the JSON part of each mock tool result.
                span["image_caption"] = result.image_caption
                span["caption_sha256"] = hashlib.sha256(
                    result.image_caption.encode()
                ).hexdigest()
        self.trace["tools"].append(span)
        return result

    def _query(
        self, name: str, arguments: dict[str, Any], **options: Any
    ) -> ToolResult:
        """Return actionable service errors without a Python stack in the planner context."""
        try:
            return ToolResult(data=self.client.call(name, arguments, **options))
        except ValueError as exc:
            from gpt_g1.agent_contracts import AgentError

            if not isinstance(exc, AgentError):
                raise
            return ToolResult(data={"code": exc.code, "error": str(exc)})

    def _prepare(self, *args: Any, **kwargs: Any) -> ToolResult:
        started = time.perf_counter()
        try:
            return self._query(*args, **kwargs)
        finally:
            self.trace["planning_s"].append(time.perf_counter() - started)

    def _clear_visual_refs(self) -> None:
        self._visual_refs.clear()
        self._current_descriptions.clear()
        self._visual_conflict = None
        self._ambiguous_marks.clear()

    def _transfer_progress(self) -> dict[str, int]:
        if self.stepwise or (
            self.infer_transfers and "declared_relations" not in self.trace
        ):
            return {"completed_transfers": self.completed_transfers}
        if self.mock_transfers == 1:
            return {}
        return {
            "completed_transfers": self.completed_transfers,
            "remaining_transfers": self.mock_transfers - self.completed_transfers,
        }

    def _require_new_view(self) -> str:
        if self.stepwise or (
            self.infer_transfers and "declared_relations" not in self.trace
        ):
            return "If another transfer is needed, call look for fresh refs. Otherwise finish."
        step = self.completed_transfers + 1
        return f"Call look now for transfer {step} of {self.mock_transfers}. All earlier refs expired."

    def _capture_tabletop(self, *, retry: bool) -> ToolResult:
        started = time.perf_counter()
        view = self._query("get_rgbd_view", {"camera": "head"})
        self.trace.setdefault("visual_captures", []).append(
            {
                "elapsed_s": time.perf_counter() - started,
                "receipt_age_s": view.data.get("receipt_age_s"),
                "retry": retry,
                "stale": view.data.get("stale") is True,
                "failed": view.is_error,
            }
        )
        return view

    @tool(readonly=True)
    def look(self) -> ToolResult:
        """Get the overhead image and the current reference for each visible track."""
        return self._tabletop_view()

    def _tabletop_view(self, rejected: _RejectedMotion | None = None) -> ToolResult:
        if not self.mock_vision:
            return ToolResult(data={"error": "No visual mock scene"})
        with self._views_lock:
            self._clear_visual_refs()
            view = self._capture_tabletop(retry=False)
            if self.compose and not view.is_error and view.data.get("stale"):
                # A cold camera pipeline can age out its first frame. Never reuse the old refs.
                view = self._capture_tabletop(retry=True)
            if view.is_error:
                return view
            data = view.data
            if self.compose and data.get("stale"):
                return ToolResult(
                    data={
                        "code": "stale_frame",
                        "error": "No current 3D view. Call look again.",
                    }
                )
            if data["observation_mode"] != self.mock_vision:
                return ToolResult(
                    data={"error": "Observation mode does not match this run"}
                )
            self.observation_reference = {"frame_id": data["frame_id"]}
            self._look_index += 1
            objects = []
            for row in data["objects"]:
                ref = f"{row['ref'][0]}{self._look_index}"
                self._visual_refs[ref] = row["ref"]
                objects.append(dict(row, ref=ref))
                if self.compose:
                    # Keep distances and pixels in separate interfaces.
                    objects[-1].pop("box_px", None)
                    if not data.get("stale", True):
                        point = data.get("simulated_surfaces_mm", {}).get(row["ref"])
                        if point is not None:
                            objects[-1]["surface_base_mm"] = point
                    guide = objects[-1].pop("registered_guide", None)
                    if guide:
                        low, high = guide["range_from_here_mm"]
                        directions = (
                            ("left", "right")
                            if guide["axis"] == "x"
                            else ("image_down", "image_up")
                        )
                        objects[-1]["guide_max_mm"] = dict(
                            zip(directions, (-low, high))
                        )
            aliases = {value: key for key, value in self._visual_refs.items()}
            public: dict[str, Any] = {"objects": objects}
            if self.completed_transfers:
                public.update(self._transfer_progress())
            caption = None
            if "selection" in data:
                selection = {
                    key: [aliases[ref] for ref in refs]
                    for key, refs in data["selection"].items()
                }
                usable = set(selection["source_refs"]) | set(selection["landmark_refs"])
                for row in objects:
                    if row["ref"] not in usable:
                        blocked = row["ref"]
                        del self._visual_refs[blocked]
                        if row.get("needs_choice"):
                            self._ambiguous_marks.update((blocked, blocked[0]))
                        row.update(ref=None, letter=blocked[0])
                if not self.compose:
                    caption = _selection_caption(selection, objects)
                public["selection"] = selection
                if caption:
                    public["action_required"] = caption
            if "graspable_comparison" in data:
                comparison = {}
                for key, value in data["graspable_comparison"].items():
                    if value in aliases:
                        ref = aliases[value]
                        value = ref if ref in self._visual_refs else None
                    comparison[key] = value
                public["graspable_comparison"] = comparison
            if self.compose:
                if self._show_vertical_order and (
                    order := data.get("simulated_vertical_order")
                ):
                    eligible = public.get("selection", {}).get(
                        "source_refs", self._visual_refs
                    )
                    vertical = {
                        "axis": order["axis"],
                        "min_gap_mm": order["min_gap_mm"],
                    }
                    for key in ("highest_surface", "lowest_surface"):
                        ref = aliases.get(order[key])
                        vertical[key] = ref if ref in eligible else None
                    public["graspable_vertical_order"] = vertical
                self._current_descriptions = {
                    row["ref"]: f"{row['color_hint']} {row['role']}"
                    for row in objects
                    if row["ref"] in self._visual_refs
                }
                if self._verified_actions:
                    public["already_verified"] = list(self._verified_actions)
                if self._mock_instruction:
                    from gpt_g1.agent_policy import visual_conflict

                    self._visual_conflict = visual_conflict(
                        self._mock_instruction,
                        objects,
                        vertical=public.get("graspable_vertical_order"),
                    )
                    if self._visual_conflict:
                        conflict = self._visual_conflict
                        public["constraint_conflict"] = conflict.copy()
                        if conflict["code"] == "unmatched_appearance":
                            caption = (
                                f"No matching {conflict['color']} {conflict['role']} in this view. "
                                "No substitution is allowed. Finish stuck without acting."
                            )
                        elif "criterion" in conflict:
                            extreme = conflict["criterion"].removesuffix("_surface")
                            caption = (
                                f"No unique {extreme} top surface can be selected. "
                                f"The required separation is {conflict['min_gap_mm']} mm. "
                                "Do not choose by the raw numbers. Finish stuck without acting."
                            )
                        elif conflict["code"] == "ambiguous_selection":
                            caption = (
                                f"Multiple {conflict['color']} objects match a required role. "
                                "No unique ref is available. Finish stuck and ask which one."
                            )
                        elif not self.completed_transfers:
                            caption = (
                                f"Requested {conflict['requested_mm']} mm exceeds the available "
                                f"{conflict['max_either_way_mm']} mm in either direction. "
                                "If that travel is required, finish stuck without acting."
                            )
                if not caption:
                    caption = _motion_caption(
                        objects, public.get("graspable_vertical_order")
                    )
                    if self._placement_only:
                        caption += (
                            " A placement includes the grasp, transport and release. "
                            "Use place_object directly. No separate approach move is needed."
                        )
                    if self._straight_axis and not self.completed_transfers:
                        caption += (
                            " For a straight coordinate match use one align entry in act. "
                            "Choose the axis and landmark from the request. Do not calculate a distance."
                        )
                if self._one_grasp:
                    public["one_grasp"] = self._one_grasp.copy()
                if rejected:
                    spans = {
                        aliases[ref]: span
                        for ref, span in data.get("simulated_spans_mm", {}).items()
                    }
                    if warning := rejected.obstruction(objects, spans):
                        public["path_warning"] = warning
            return ToolResult(
                data=public,
                images=[Path(data["labeled_artifact"]).read_bytes()],
                image_caption=caption,
            )

    def _attach_view(
        self, result: ToolResult, rejected: _RejectedMotion | None = None
    ) -> ToolResult:
        """Refresh within the current operation. The next choice stays with the planner."""
        if not self.mock_refresh:
            return result
        self.raise_if_cancelled()
        started = time.perf_counter()
        stale = self.compose and result.data.get("code") == "stale_scene"
        view = self._tabletop_view(rejected) if rejected else self.look()
        self.trace["refreshes"].append(
            {
                "elapsed_s": time.perf_counter() - started,
                "ok": not view.is_error,
            }
        )
        if view.is_error:
            result.data["view_error"] = view.data.get("code", "unavailable")
            result.data["next_step"] = (
                "No motion was sent. Call look for a current view before deciding."
                if stale
                else self._require_new_view()
            )
            return result
        if result.data.get("code") == "stale_scene":
            result.data["error"] = (
                "The previous view expired. No transfer was performed."
            )
        update = {**result.data, **view.data}
        if stale:
            update["last_action_executed"] = False
            notice = (
                "The scene changed before execution. Your last action did not run. "
            )
            conflict = update.get("constraint_conflict", {}).get("code")
            if conflict in ("unmatched_appearance", "ambiguous_selection"):
                update["next_step"] = (
                    "A required role is absent. Call finish with status stuck."
                    if conflict == "unmatched_appearance"
                    else "A required role has no unique ref. Call finish with status stuck."
                )
                caption = notice + view.image_caption
            elif warning := update.get("path_warning"):
                update["next_step"] = (
                    "The requested slide is blocked in the new view. Do not retry it or take a detour."
                )
                caption = (
                    notice
                    + f"Obstacle {warning['obstacle_ref']} blocks segment {warning['segment']} "
                    "of the proposed path. If that path is required, finish with status stuck now. "
                    "Do not attempt another move along it."
                )
            else:
                update["next_step"] = (
                    "Use this fresh view to reassess the pending step. "
                    "Skip only already_verified actions."
                )
                if rejected:
                    # Retain the model's proposed operations but no expired object refs.
                    update["unexecuted_path"] = [
                        {"align": move.align}
                        if isinstance(move, _Alignment)
                        else move.model_dump()
                        for move in rejected.path
                    ]
                caption = (
                    f"{view.image_caption} "
                    + notice
                    + "This is a fresh measurement. Recheck the pending step, choose its current refs "
                    "and perform it if possible. A changed view alone is no reason to stop."
                )
            return ToolResult(data=update, images=view.images, image_caption=caption)
        if "action_required" not in update and self.stepwise:
            update["next_step"] = (
                "Check the original instruction against verified transfers. If complete, finish now. "
                "Otherwise use only these fresh refs for the next requested transfer."
            )
            if self.compose:
                update["next_step"] = (
                    "These are new refs. Skip all already_verified actions. "
                    "Finish now if done, otherwise perform only the next requested action."
                )
        elif "action_required" not in update:
            update["next_step"] = (
                "Fresh image and refs above. Choose place_object directly for the pending transfer "
                "if the selection is clear. If ambiguous, finish with status stuck."
            )
        # On success, next_step and already_verified take precedence over the
        # pre-action reminders used for the initial or rejected observation.
        return ToolResult(
            data=update,
            images=view.images,
            image_caption=None if self.compose else view.image_caption,
        )

    @tool
    def place_object(
        self,
        source_ref: str,
        target_ref: str,
        relation: Literal["inside", "left_of", "right_of"],
    ) -> ToolResult:
        """Recheck the current refs and perform one simulated transfer with local feedback.

        Args:
            source_ref: Full ref of the graspable object in the latest view.
            target_ref: Full ref of a different landmark or destination container.
            relation: Where the source must end up relative to the target.
        """
        return self._place_one(source_ref, target_ref, relation)

    @tool
    def act(
        self,
        source_ref: str,
        path: Annotated[list[_Move | _Alignment], Field(min_length=1, max_length=8)],
    ) -> ToolResult:
        """Grasp once, follow the entire path in order, release at original height and withdraw.

        Args:
            source_ref: Full current ref of the graspable object.
            path: One entry per requested displacement, including every turn and return.
                Use positive mm. image_up and image_down stay level. lift and lower change height.
                To match a landmark coordinate, use align and target_ref instead of a distance.
        """
        if not self.compose:
            return ToolResult(
                data={"error": "Relative moves require a composed mock task"}
            )
        landmarks = [move.target_ref for move in path if isinstance(move, _Alignment)]
        blocked = self._check_action(source_ref, *landmarks, path=path)
        if blocked is not None:
            return blocked
        if self._one_grasp and (
            len(path) - len(landmarks) < self._one_grasp["min_distance_entries"]
            or (self._one_grasp["needs_alignment"] and not landmarks)
        ):
            return ToolResult(
                data={
                    "code": "incomplete_path",
                    "error": "No motion was sent. Each act releases the object. "
                    "Retry in ONE act with all distance and alignment entries in a single path.",
                    "one_grasp": self._one_grasp.copy(),
                }
            )
        self.last_task = None
        prepared = self._prepare(
            "prepare_visual_motion",
            {
                "source_ref": self._visual_refs[source_ref],
                "moves_mm": [
                    move.delta()
                    if isinstance(move, _Move)
                    else {
                        "align": move.align,
                        "target_ref": self._visual_refs[move.target_ref],
                    }
                    for move in path
                ],
            },
        )
        return self._run_visual(prepared, "motion", {}, source_ref, path=path)

    def _check_action(
        self, *refs: str, path: list[_Move | _Alignment] | None = None
    ) -> ToolResult | None:
        if (
            not self.mock_vision
            or self.client.ready["validation_scope"] != "simulation_only"
        ):
            return ToolResult(
                data={"error": "Only visual mock scenes accept view references"}
            )
        if (
            self.completed_transfers >= self.mock_transfers
            or "concluded_transfers" in self.trace
        ):
            return ToolResult(
                data={
                    "code": "transfer_limit",
                    "error": "No transfer made. The allowed sequence has ended.",
                }
            )
        if len(self.trace["executions"]) != self.completed_transfers:
            return ToolResult(
                data={
                    "code": "incomplete_transfer",
                    "error": "Previous transfer did not complete. Stop and report.",
                }
            )
        if (
            self._visual_conflict
            and self._visual_conflict["code"] == "unmatched_appearance"
        ):
            return ToolResult(
                data={
                    **self._visual_conflict,
                    "error": "A requested appearance has no matching visible role. No action was sent. Finish stuck.",
                }
            )
        if self._ambiguous_marks.intersection(refs) or (
            self._visual_conflict
            and self._visual_conflict["code"] == "ambiguous_selection"
        ):
            return ToolResult(
                data={
                    "code": "ambiguous_selection",
                    "error": "No unique match for a required selection. Finish with status stuck and ask which one. Do not retry.",
                }
            )
        if any(ref not in self._visual_refs for ref in refs):
            if self.compose and self._current_descriptions:
                return ToolResult(
                    data={
                        "code": "unknown_reference",
                        "error": "No action was sent. Retry only the missing action with current refs.",
                        "current_refs": self._current_descriptions.copy(),
                        "already_verified": list(self._verified_actions),
                    }
                )
            if (
                self.mock_transfers > 1
                and not self._visual_refs
                and not self._ambiguous_marks
            ):
                return ToolResult(
                    data={
                        "code": "unknown_reference",
                        "error": "No transfer was made. " + self._require_new_view(),
                        **self._transfer_progress(),
                    }
                )
            return ToolResult(
                data={
                    "code": "unknown_reference",
                    "error": "Copy both full refs from the latest look."
                    if len(refs) == 2
                    else "Copy the full source ref from the latest look.",
                }
            )
        if self.compose and self._mock_instruction:
            from gpt_g1.agent_policy import contradicts_visual_roles

            chosen = [self._current_descriptions[ref] for ref in refs]
            if contradicts_visual_roles(self._mock_instruction, chosen):
                return ToolResult(
                    data={
                        "code": "role_mismatch",
                        "error": "No action was sent. A selected color matches but its role does not. "
                        "Recheck both the role and color in the current view.",
                    }
                )
        if self._placement_only and path:
            return ToolResult(
                data={
                    "code": "unrequested_motion",
                    "error": "No action was sent. No separate path was requested. "
                    "Use place_object for the transfer with the current refs.",
                }
            )
        if self._straight_axis and (
            not path
            or len(path) != 1
            or not isinstance(path[0], _Alignment)
            or path[0].align != self._straight_axis
        ):
            return ToolResult(
                data={
                    "code": "alignment_required",
                    "error": "No motion was sent. A straight coordinate match requires act "
                    "with a single align entry on the stated axis. Use the current refs. "
                    "Do not substitute a placement or a distance.",
                }
            )
        return None

    def _place_one(
        self, source_ref: str, target_ref: str, proposal: str | list[str]
    ) -> ToolResult:
        blocked = self._check_action(source_ref, target_ref)
        if blocked is not None:
            return blocked
        if self._one_grasp:
            return ToolResult(
                data={
                    "code": "incomplete_path",
                    "error": "A placement cannot verify this one-grasp path. No motion was sent. Use act.",
                }
            )
        if self.infer_transfers != isinstance(proposal, list):
            return ToolResult(
                data={
                    "code": "invalid_plan",
                    "error": "Check the declared placement parameters.",
                }
            )
        if isinstance(proposal, list):
            if not 1 <= len(proposal) <= 4 or any(
                step not in ("inside", "left_of", "right_of") for step in proposal
            ):
                return ToolResult(
                    data={
                        "code": "invalid_plan",
                        "error": "Supply one to four valid relations.",
                    }
                )
            previous = self.trace.get("declared_relations")
            if previous is not None and proposal != previous:
                return ToolResult(
                    data={
                        "code": "changed_plan",
                        "error": "Repeat the original full relations list.",
                        "declared_relations": previous.copy(),
                        **self._transfer_progress(),
                    }
                )
            relation = proposal[self.completed_transfers]
        else:
            relation = proposal
        self.last_task = None
        prepared = self._prepare(
            "prepare_visual_skill",
            {
                "source_ref": self._visual_refs[source_ref],
                "target_ref": self._visual_refs[target_ref],
                "relation": relation,
            },
        )
        if (
            not prepared.is_error
            and isinstance(proposal, list)
            and "declared_relations" not in self.trace
        ):
            self.trace["declared_relations"] = proposal.copy()
            self.mock_transfers = len(proposal)
        return self._run_visual(
            prepared, "pick_place", {"relation": relation}, source_ref, target_ref
        )

    def _run_visual(
        self,
        prepared: ToolResult,
        kind: str,
        details: dict[str, Any],
        source_ref: str,
        target_ref: str | None = None,
        *,
        path: list[_Move | _Alignment] | None = None,
    ) -> ToolResult:
        if prepared.is_error:
            if prepared.data.get("code") == "stale_scene":
                rejected = (
                    _RejectedMotion(source_ref, path, self._current_descriptions.copy())
                    if path
                    else None
                )
                self._clear_visual_refs()
                return self._attach_view(prepared, rejected)
            return prepared
        source = self._current_descriptions.get(source_ref)
        target = self._current_descriptions.get(target_ref) if target_ref else None
        self._clear_visual_refs()
        result = self._execute_plan(prepared.data, task_kind=kind)
        verdict = "motion_verified" if kind == "motion" else "placement_verified"
        if result.is_error:
            cause = result.data["error"]
            return ToolResult(
                data={
                    "code": cause.get("code", "execution_failed")
                    if isinstance(cause, dict)
                    else "execution_failed",
                    "error": "Transfer failed after dispatch. Do not replay. Finish with status stuck.",
                    verdict: False,
                }
            )
        confirmed = self._last_verified()
        if confirmed:
            self.completed_transfers += 1
            if kind == "motion":
                evidence = self.trace["executions"][-1]["motion"]
                details["measured_moves_mm"] = [
                    [round(1000 * (b - a), 3) for a, b in zip(start, end)]
                    for start, end in zip(
                        evidence["positions_m"], evidence["positions_m"][1:]
                    )
                ]
            if self.compose:
                self._verified_actions.append(
                    {
                        "source": source,
                        **details,
                        **({"target": target} if target else {}),
                    }
                )
        response = ToolResult(
            data={
                verdict: confirmed,
                **self._transfer_progress(),
                **details,
                "command_count": result.data["command_count"],
            }
        )
        if confirmed and self.completed_transfers < self.mock_transfers:
            if self.mock_refresh:
                return self._attach_view(response)
            response.data["next_step"] = self._require_new_view()
        return response

    @tool(readonly=True)
    def observe_scene(self) -> ToolResult:
        """Read current cached state; images are requested separately when useful."""
        observation = self.client.call("observe_scene")
        self.observation_reference = {"observation_id": observation["observation_id"]}
        return ToolResult(data=observation)

    @tool(readonly=True)
    def inspect_pick_place(self) -> ToolResult:
        """List registered object and target IDs, not unverified visual candidates.

        Check missing prerequisites before planning. Empty or ambiguous lists
        require scene setup or explicit selection, never an assumed first item.
        """
        data = self.client.call("inspect_pick_place")
        self.observation_reference = {"observation_id": data["observation_id"]}
        if data["validation_scope"] == "simulation_only":
            if self._mock_instruction is not None:
                evidence = self._role_evidence(data)
                missing = [role for role, ids in evidence.items() if not ids]
                if missing:
                    return ToolResult(
                        data={
                            "object_ids": data["object_ids"],
                            "target_ids": data["target_ids"],
                            "unresolved_roles": missing,
                            "next_step": "The requested role has no supported match in the registered scene. "
                            "Leave everything untouched. Call finish with status stuck and ask for clarification.",
                        }
                    )
            roles = (
                tuple(sorted(data["object_ids"])),
                tuple(sorted(data["target_ids"])),
                len(self.trace["executions"]),
            )
            if self._last_roles == roles:
                # A new observation UUID is not evidence of a new candidate.
                return ToolResult(
                    data={
                        "unchanged_roles": True,
                        "object_ids": data["object_ids"],
                        "target_ids": data["target_ids"],
                        "next_step": "These are all registered IDs. Repeating inspection cannot add a missing role. "
                        "If either requested item is absent or ambiguous, call finish now with status stuck. "
                        "Never substitute or move another item.",
                    }
                )
            self._last_roles = roles
        return ToolResult(data=data)

    def _role_evidence(self, roles: dict[str, Any]) -> dict[str, list[str]]:
        from gpt_g1.agent_policy import grounded_roles

        return grounded_roles(self._mock_instruction, roles)

    @tool(readonly=True)
    def get_camera_frame(self, camera: str) -> ToolResult:
        """Fetch one current camera view when visual inspection is needed."""
        if self.client.ready["validation_scope"] == "simulation_only":
            return ToolResult(data={"error": "The mock fixture has no camera images"})
        metadata = self.client.call("get_camera_frame", {"camera": camera})
        self.observation_reference = {
            "camera": camera,
            "artifact": metadata.get("artifact"),
        }
        path = metadata.get("view_artifact")
        return ToolResult(
            data=metadata, images=[Path(path).read_bytes()] if path else []
        )

    @tool(readonly=True)
    def get_rgbd_view(
        self,
        camera: Literal["head", "hand_left", "hand_right"],
        queries: Annotated[list[_Query], Field(min_length=1, max_length=4)]
        | None = None,
        compare: bool = False,
        support_box_px: Annotated[list[int], Field(min_length=4, max_length=4)]
        | None = None,
    ) -> ToolResult:
        """Read a native PNG and its frame ID for same-frame surface queries.

        Args:
            camera: Source RGB-D camera.
            queries: Optional find_object queries to measure known colors or
                previous candidates in the same call. Check stale and matches.
            compare: Rank surfaces by depth, width and x. Include a read-only base frame preview when available.
            support_box_px: With queries, enclose all roles and enough near-frontal support
                in [left,top,right,bottom) to measure signed distances toward the camera.
        """
        args: dict[str, Any] = {"camera": camera}
        if queries is not None:
            args["queries"] = [query.model_dump(exclude_none=True) for query in queries]
        if compare:
            args["compare"] = True
        if support_box_px is not None:
            args["support_box_px"] = support_box_px
        return self._image_result(self._query("get_rgbd_view", args))

    def _image_result(self, result: ToolResult) -> ToolResult:
        if result.is_error:
            return result
        metadata = result.data
        image = Path(metadata["view_artifact"]).read_bytes()
        if self._sam3 is not None:
            with self._views_lock:
                self._views[metadata["frame_id"]] = image, metadata["size_px"]
                if len(self._views) > 6:
                    del self._views[next(iter(self._views))]
        self.observation_reference = {
            "frame_id": metadata["frame_id"],
            "camera": metadata["camera"],
        }
        public = {
            key: value
            for key, value in metadata.items()
            if key not in {"view_artifact", "profile_sha256", "captured_monotonic_s"}
        }
        return ToolResult(data=public, images=[image])

    @tool(readonly=True)
    def segment_object(
        self,
        frame_id: str,
        queries: Annotated[list[_Segment], Field(min_length=1, max_length=2)],
        min_score: Annotated[float, Field(ge=0, le=1)] = 0.2,
        compare: bool = False,
    ) -> ToolResult:
        """Measure top-ranked local SAM3 masks, not verified object identities.

        Args:
            frame_id: Retained native view ID.
            queries: Distinct short labels with one text prompt or one native
                point_px [u,v] each. Two masks also yield an optical offset.
            min_score: Minimum segmentation score (default 0.2).
            compare: Compare non-overlapping surfaces and request a base frame preview.
        """
        import numpy as np

        with self._views_lock:
            view = self._views.get(frame_id)
        if view is None:
            return ToolResult(data={"error": "Request a current get_rgbd_view first"})
        image, size = view
        width, height = size
        if len({query.label for query in queries}) != len(queries):
            return ToolResult(data={"error": "Use distinct role labels"})
        for query in queries:
            if (query.prompt is not None) == (query.point_px is not None) or (
                query.prompt is not None and not query.prompt.strip()
            ):
                return ToolResult(
                    data={"error": "Supply exactly one prompt or point_px"}
                )
            if query.point_px is not None:
                column, row = query.point_px
                if not 0 <= column < width or not 0 <= row < height:
                    return ToolResult(data={"error": "Point outside the native view"})
        started = time.perf_counter()
        masks = []
        scores = []
        for query in queries:
            try:
                segment = self._sam3.segment(
                    image,
                    text_prompt=query.prompt,
                    point=query.point_px[::-1] if query.point_px is not None else None,
                    min_score=min_score,
                )
            except (RuntimeError, OSError, ValueError) as exc:
                return ToolResult(
                    data={"error": f"Local segmentation failed: {type(exc).__name__}"}
                )
            if segment.score is not None and not (
                type(segment.score) in (int, float)
                and math.isfinite(segment.score)
                and 0 <= segment.score <= 1
            ):
                return ToolResult(data={"error": "Invalid segmentation score"})
            if segment.found:
                if segment.score is None or segment.score < min_score:
                    return ToolResult(data={"error": "Mask lacks required score"})
                mask = segment.mask
                if not isinstance(mask, np.ndarray) or mask.shape != (height, width):
                    return ToolResult(data={"error": "Mask must match the native view"})
            else:
                mask = np.zeros((height, width), dtype=bool)
            packed = np.packbits(mask, bitorder="little").tobytes()
            masks.append(
                {
                    "label": query.label,
                    "size_px": size,
                    "bits_base64": base64.b64encode(packed).decode("ascii"),
                }
            )
            scores.append(segment.score)
        segment_ms = round((time.perf_counter() - started) * 1000, 3)
        result = self._query(
            "measure_masks",
            {
                "frame_id": frame_id,
                "masks": masks,
                **({"compare": True} if compare else {}),
            },
        )
        if result.is_error:
            return result
        data = result.data
        for match, score in zip(data["matches"], scores, strict=True):
            match["segmentation_score"] = score
        data.update(basis="sam3_top_mask_only", segmentation_ms=segment_ms)
        return result

    @tool(readonly=True)
    def find_object(
        self,
        frame_id: str,
        queries: Annotated[list[_Query], Field(min_length=1, max_length=4)],
        compare: bool = False,
    ) -> ToolResult:
        """Find colored surfaces, not semantic identities. Check status and stale.

        Args:
            frame_id: View to inspect. Two roles also yield a camera-frame offset.
            queries: Distinct short role labels. Choose one of point_px [u,v],
                rgb [0..255,0..255,0..255] or reference_id (candidate_id from
                an earlier same-camera view). Optional native box_px [left,top,
                right,bottom) and per-channel tolerance 0..80 (default 35).
            compare: Rank surfaces by depth, width and x. Include a read-only base frame preview when available.
        """
        return self._query(
            "find_object",
            {
                "frame_id": frame_id,
                "queries": [query.model_dump(exclude_none=True) for query in queries],
                **({"compare": True} if compare else {}),
            },
        )

    @tool(readonly=True)
    def refine_object(
        self,
        frame_id: str,
        candidate_ids: Annotated[list[str], Field(min_length=1, max_length=4)],
        compare: bool = False,
    ) -> ToolResult:
        """Capture and remeasure appearances on a newer same-camera view.

        Args:
            frame_id: Original frame holding the candidates.
            candidate_ids: One candidate per distinct role. Full-frame color
                search does not establish identity; inspect the image and status.
            compare: Recompute rankings and any base frame preview on the new view.
        """
        return self._image_result(
            self._query(
                "refine_object",
                {
                    "frame_id": frame_id,
                    "candidate_ids": candidate_ids,
                    **({"compare": True} if compare else {}),
                },
            )
        )

    @tool(readonly=True)
    def measure_rgbd(
        self,
        frame_id: str,
        regions: Annotated[list[_Region], Field(min_length=1, max_length=8)],
        compare: bool = False,
        support_box_px: Annotated[list[int], Field(min_length=4, max_length=4)]
        | None = None,
    ) -> ToolResult:
        """Measure visible surfaces in optical meters, never a robot target.

        Args:
            frame_id: ID from get_rgbd_view.
            regions: Short labels and native box_px [left,top,right,bottom).
                Center on valid depth. Check each result and stale.
            compare: Return depth, width and horizontal extremes and any base frame preview.
                Overlap or missing depth prevents ranking. Close ties yield null.
            support_box_px: Enclose the regions and surrounding near-frontal plane.
                Signed distances are positive toward the camera. Check support_plane.available.
        """
        return self._query(
            "measure_rgbd",
            {
                "frame_id": frame_id,
                "regions": [region.model_dump() for region in regions],
                **({"compare": True} if compare else {}),
                **(
                    {"support_box_px": support_box_px}
                    if support_box_px is not None
                    else {}
                ),
            },
        )

    @tool(readonly=True)
    def geometry_status(self) -> ToolResult:
        """Report calibrated geometry and detector prerequisites for native G1."""
        if self.client.ready["validation_scope"] == "simulation_only":
            return ToolResult(
                data={
                    "validation_scope": "simulation_only",
                    "geometry": "synthetic_fixture",
                }
            )
        return ToolResult(data=self.client.call("geometry_status"))

    @tool(readonly=True)
    def get_arm_pose(self, side: Literal["left", "right"]) -> ToolResult:
        """Read the URDF wrist link7 pose in base_link and seven joint angles."""
        if self.client.ready["validation_scope"] == "simulation_only":
            return ToolResult(
                data={"error": "The mock pick/place fixture has no native arm poses"}
            )
        pose = self.client.call("get_arm_pose", {"side": side})
        self.observation_reference = {
            "tool": "get_arm_pose",
            "side": side,
            "pose": pose,
        }
        return ToolResult(data=pose)

    @tool
    def move_arm_joints(
        self,
        side: Literal["left", "right"],
        joint_positions_rad: list[float],
    ) -> ToolResult:
        """Move one arm to seven absolute joint angles; wait for measured arrival.

        Args:
            side: Arm to move.
            joint_positions_rad: Seven absolute angles in radians, from current state.
        """
        return self._run_sequence(
            side, {"kind": "joint_path", "waypoints_rad": [joint_positions_rad]}
        )

    @tool
    def move_arm(
        self,
        side: Literal["left", "right"],
        delta_xyz_m: list[float],
        delta_rpy_rad: list[float] | None = None,
    ) -> ToolResult:
        """Offset the URDF wrist link7 in base_link; wait for joint feedback.

        Args:
            side: Arm to move.
            delta_xyz_m: Translation [x, y, z] in meters in base_link.
            delta_rpy_rad: Optional extrinsic XYZ rotation in base_link, radians.

        The path interpolates joints to the endpoint. The controlled point is
        link7, not an inferred finger TCP. Camera calibration is not required.
        """
        step = {"kind": "cartesian_delta", "delta_xyz_m": delta_xyz_m}
        if delta_rpy_rad is not None:
            step["delta_rpy_rad"] = delta_rpy_rad
        return self._run_sequence(side, step)

    @tool
    def set_gripper(
        self,
        side: Literal["left", "right"],
        target_normalized: float,
        expected_raw: list[float] | None = None,
    ) -> ToolResult:
        """Set one gripper and return its settled measured position.

        Args:
            side: Gripper to control.
            target_normalized: SDK target in [0, 1].
            expected_raw: Optional measured [low, high] position interval.

        Without an interval, completion means feedback settled, not verified
        target opening or object grasp. No millimeter mapping is assumed.
        """
        step = {"kind": "gripper", "target_normalized": target_normalized}
        if expected_raw is not None:
            step["expected_raw"] = expected_raw
        return self._run_sequence(side, step)

    @tool
    def resume_motion(self, side: Literal["left", "right"]) -> ToolResult:
        """Request SERVO from stationary STOP after checking the selected arm.

        This changes the shared motion-controller mode without issuing arm
        targets or resetting the robot. Startup never calls it automatically.
        """
        return self._run_sequence(side, {"kind": "resume_motion"})

    @tool
    def stop_motion(self, side: Literal["left", "right"]) -> ToolResult:
        """Request shared-controller STOP and verify selected-arm stationary feedback.

        During a running tool, use session cancellation to interrupt that action.
        This tool runs at the next available tool boundary.
        """
        return self._run_sequence(side, {"kind": "stop_motion"})

    def _can_command(self) -> bool:
        return bool(
            self.client.ready.get(
                "can_command",
                self.client.ready["validation_scope"] == "simulation_only",
            )
        )

    def _run_sequence(self, side: str, step: dict[str, Any]) -> ToolResult:
        self.last_task = None
        if not self._can_command():
            return ToolResult(
                data={
                    "error": "This session cannot command G1; select g1-control for native actions"
                }
            )
        if self.client.ready["validation_scope"] == "simulation_only":
            return ToolResult(
                data={
                    "error": "The mock fixture supports run_pick_place; direct actions use the native G1 backend"
                }
            )
        observation = self.client.call("observe_scene")
        part = "gripper" if step["kind"] == "gripper" else "arm"
        plan = self._prepare(
            "prepare_skill",
            {
                "skill_id": f"g1.sequence.{side}.v1",
                "observation_id": observation["observation_id"],
                "steps": [step],
                "constraints": {"allowed_parts": [f"{side}_{part}"]},
            },
            timeout_s=120,
        )
        if plan.is_error:
            return plan
        return self._execute_plan(plan.data, task_kind="actuator_sequence")

    @tool(readonly=True)
    def prepare_pick_place(
        self,
        object_id: str | None = None,
        target_id: str | None = None,
        side: str = "left",
    ) -> ToolResult:
        """Preview a skill without motion. Only a unique mock role can omit its ID."""
        scope = self.client.ready["validation_scope"]
        if scope != "simulation_only" and (object_id is None or target_id is None):
            return ToolResult(
                data={
                    "code": "missing_roles",
                    "error": "Native tasks require both registered IDs",
                }
            )
        observation = self.client.call("observe_scene")
        if observation["validation_scope"] != scope:
            return ToolResult(
                data={
                    "code": "scope_mismatch",
                    "error": "Observation and session scopes disagree",
                }
            )
        if scope == "simulation_only":
            from gpt_g1.agent_contracts import AgentError
            from gpt_g1.agent_policy import demo_intent, resolve_intent, scene_roles

            if side != "left":
                return ToolResult(
                    data={"error": "Mock fixture supports only the left arm"}
                )
            intent = demo_intent()
            if object_id is not None:
                intent["object_id"] = object_id
            if target_id is not None:
                intent["target_id"] = target_id
            try:
                request = resolve_intent(intent, observation)
                if self._mock_instruction is not None:
                    evidence = self._role_evidence(scene_roles(observation))
                    if any(
                        request[role] not in matches
                        for role, matches in evidence.items()
                    ):
                        return ToolResult(
                            data={
                                "code": "ungrounded_role",
                                "error": "The proposed binding lacks evidence in the instruction. "
                                "No action sent. Stop with status stuck and ask for clarification.",
                            }
                        )
            except AgentError as exc:
                return ToolResult(data={"code": exc.code, "error": str(exc)})
            return self._prepare("prepare_skill", request)
        return self._prepare(
            "prepare_manipulation",
            {
                "object_id": object_id,
                "target_id": target_id,
                "side": side,
                "observation_id": observation["observation_id"],
            },
            timeout_s=120,
        )

    @tool
    def run_pick_place(
        self,
        object_id: str | None = None,
        target_id: str | None = None,
        side: str = "left",
    ) -> ToolResult:
        """Run the full skill with local checks and wait for its terminal event.

        Native tasks require both registered IDs. In mock only, omit a role
        if the task specifies the sole graspable object or sole container.
        """
        self.last_task = None
        if not self._can_command():
            return ToolResult(
                data={"error": "This native G1 session is observation-only"}
            )
        prepared = self.prepare_pick_place(
            object_id=object_id, target_id=target_id, side=side
        )
        if prepared.is_error:
            return prepared
        result = self._execute_plan(prepared.data, task_kind="pick_place")
        if (
            self.client.ready["validation_scope"] == "simulation_only"
            and not result.is_error
        ):
            request = prepared.data["request"]
            return ToolResult(
                data={
                    "task": result.data["task"],
                    "command_count": result.data["command_count"],
                    "memory_candidate": result.data["memory_candidate"],
                    "object_id": request["object_id"],
                    "target_id": request["target_id"],
                    "placement_verified": self._last_verified(),
                    "next_step": "Check the requested roles. If complete call finish with status success. Do not repeat.",
                }
            )
        return result

    def _execute_plan(self, plan: dict[str, Any], *, task_kind: str) -> ToolResult:
        task = self.client.call(
            "start_skill",
            {
                "plan_id": plan["plan_id"],
                "request_id": "rpent_" + uuid.uuid4().hex,
            },
        )
        binding = plan.get("manipulation") or plan.get("request", {})
        execution = {
            "execution_id": task["execution_id"],
            "kind": task_kind,
            "scope": task["validation_scope"],
            "object_id": binding.get("object_id"),
            "target_id": binding.get("target_id"),
            "outcome": "unconfirmed",
            "task_verified": False,
            "object_task_success": None,
            "executor_ms": None,
        }
        self.trace["executions"].append(execution)
        self.last_task = self.client.wait_task(
            task["execution_id"], cancel_check=self.raise_if_cancelled
        )
        episode = self.client.call(
            "export_episode", {"execution_id": task["execution_id"]}
        )
        execution.update(episode_timing(episode, task_kind))
        self.state.save(task["execution_id"] + ".json", episode, step=None)
        from gpt_g1.agent_memory import MemoryStore, evaluate_episodes

        candidate = MemoryStore(self.client.data_dir / "memory").ingest(episode)
        self.state.save(
            task["execution_id"] + "_evaluation.json",
            evaluate_episodes([episode]),
            step=None,
        )
        result = {
            "task": self.last_task,
            "command_count": self.last_task["command_count"],
            "memory_candidate": candidate["memory_id"],
            "feedback_events": [
                event["data"]
                for event in episode["events"]
                if event["kind"]
                in {
                    "target_reached",
                    "gripper_target_reached",
                    "gripper_feedback_settled",
                    "motion_mode_confirmed",
                    "motion_stop_result",
                }
            ],
        }
        if self.last_task["status"] != "completed":
            result["error"] = self.last_task.get("error") or {
                "code": self.last_task["status"]
            }
        return ToolResult(data=result)

    @tool(readonly=True)
    def search_experience(self, skill_id: str) -> ToolResult:
        """Retrieve candidates matching this session's exact model, calibration and validation scope."""
        observation = self.client.call("observe_scene")
        return ToolResult(
            data={
                "candidates": self.client.call(
                    "search_memory",
                    {
                        "skill_id": skill_id,
                        "identity": observation["identity"],
                        "validation_scope": observation["validation_scope"],
                    },
                )
            }
        )

    @tool(readonly=True)
    def finish(
        self,
        status: str,
        summary: str,
        assessment: Literal["executor", "agent_observation"] = "executor",
    ) -> ToolResult:
        """Finish with an executor verdict or an explicitly attributed agent assessment.

        Agent observations after direct actions do not become detector evidence
        or independently verified object-task successes in stored episodes.
        """
        observed_native = bool(
            self.observation_reference
            and self.client.ready["validation_scope"] != "simulation_only"
        )
        if status == "success" and self._unresolved_placement:
            return ToolResult(
                data={
                    "code": "unresolved_placement",
                    "error": "The last placement was not verified. Do not count it. If blocked, finish stuck.",
                    **self._transfer_progress(),
                }
            )
        if (
            self.stepwise
            and status == "success"
            and self._last_verified()
            and 0 < self.completed_transfers == len(self.trace["executions"])
        ):
            self.trace["concluded_transfers"] = self.completed_transfers
        if status == "success" and not (
            self.solved() or (assessment == "agent_observation" and observed_native)
        ):
            if self.mock_transfers > 1:
                failed = len(self.trace["executions"]) != self.completed_transfers
                return ToolResult(
                    data={
                        "code": "unfinished_sequence",
                        "error": "A transfer failed. Stop and report stuck."
                        if failed
                        else "The requested sequence is incomplete. Check the next instruction.",
                        **self._transfer_progress(),
                    }
                )
            return ToolResult(data={"error": "No independently verified task success"})
        result = {
            "_finish": True,
            "status": status,
            "summary": summary,
            "assessment": assessment,
            "observation_reference": self.observation_reference,
            "object_task_success_verified": self.solved(),
        }
        self.state.save("task_assessment.json", result, step=None)
        return ToolResult(data=result)

    def get_env_state(
        self, *, command: dict[str, Any], result: dict[str, Any], elapsed_s: float
    ) -> ToolResult:
        observation = self.client.call("observe_scene")
        self.observation_reference = {"observation_id": observation["observation_id"]}
        with self.state.record_step(
            state=observation,
            terminated=self.solved(),
            command=command,
            result=result,
            elapsed_s=elapsed_s,
        ):
            self.state.save("observation.json", observation)
        if self.mock_vision:
            return ToolResult(data=result)
        return ToolResult(data=dict(observation, **result))

    def _last_verified(self) -> bool:
        return bool(
            self.last_task
            and self.last_task["status"] == "completed"
            and self.last_task.get("task_verified") is True
            and self.last_task.get("object_task_success") is True
        )

    def solved(self) -> bool:
        if self._unresolved_placement:
            return False
        expected = (
            self.trace.get("concluded_transfers")
            if self.stepwise
            else self.mock_transfers
        )
        if self.mock_vision and self.completed_transfers != expected:
            return False
        return self._last_verified()

    def close(self) -> None:
        try:
            super().close()
            self.state.save("g1_trace.json", self.trace, step=None)
        finally:
            self.client.close()
