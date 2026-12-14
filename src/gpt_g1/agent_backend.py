"""Persistent backend contract and an explicitly synthetic backend.

This module imports no robot SDK and has no network or hardware entry point.
Future hardware implementations must honor cancellation/deadlines while
tracking, supply fresh measured feedback, and stop from the command-owner
thread. The mock's predicates are injected facts, not perception algorithms.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import threading
import time
from typing import Callable, Protocol
import uuid

from .agent_contracts import (METRIC_MOCK_VIEWS, MOCK_VIEWS, SURFACE_ORDERS, Action, AgentError, Entity, Feedback, Guide,
                              Identity, MotionRequest, PreparedPlan, WorldState, fields, identifier, number)
from .agent_placement import inside

FAULTS = ("none", "grasp_miss", "support_missing", "drop_during_transport",
          "feedback_stale", "target_miss", "motion_timeout", "controller_error",
          "delayed_grasp_evidence", "swap_once")


def _fixture_entities(scene):
    if scene is None:
        default = Path(__file__).resolve().parents[2] / "config/mock_scene.json"
        scene = json.loads(default.read_text(encoding="utf8"))
    fields(scene, {"schema_version", "entities"})
    rows = scene["entities"]
    if scene["schema_version"] != "g1-mock-scene-v1" or not isinstance(rows, list) or not 1 <= len(rows) <= 64:
        raise AgentError("invalid_scene", "Expected a g1-mock-scene-v1 with 1 to 64 entities")
    entities = {}
    for row in rows:
        fields(row, {"entity_id", "kind", "position_m", "size_m"}, {"rgb", "shape", "guide", "aliases"})
        name = identifier(row["entity_id"], "entity_id")
        aliases = row.get("aliases", [])
        if (not isinstance(aliases, list) or len(aliases) > 16
                or any(not isinstance(label, str) or not label.strip() or len(label) > 64
                       or not label.isprintable() for label in aliases)):
            raise AgentError("invalid_scene", "Use up to 16 short text labels for each simulated entity")
        if "rgb" in row and (not isinstance(row["rgb"], list) or len(row["rgb"]) != 3
                             or any(type(v) is not int or not 0 <= v <= 255 for v in row["rgb"])):
            raise AgentError("invalid_scene", "RGB must have three integer channels in [0,255]")
        if row.get("shape", "rectangle") not in ("rectangle", "ellipse"):
            raise AgentError("invalid_scene", "Choose rectangle or ellipse")
        if row["kind"] == "container" and row.get("shape", "rectangle") != "rectangle":
            raise AgentError("invalid_scene", "Mock interiors are rectangular")
        if name in entities or row["kind"] not in ("graspable", "container"):
            raise AgentError("invalid_scene", "Use distinct IDs and graspable or container roles")
        for key in ("position_m", "size_m"):
            if not isinstance(row[key], list) or len(row[key]) != 3:
                raise AgentError("invalid_scene", f"{key} requires three values in meters")
        position = tuple(number(value, "position_m", -10, 10) for value in row["position_m"])
        size = tuple(number(value, "size_m", 1e-6, 10) for value in row["size_m"])
        guide = Guide.from_dict(row["guide"], row["kind"], position) if "guide" in row else None
        entities[name] = Entity(name, row["kind"], position, size, guide, tuple(aliases))
    return tuple(entities.values())


class Backend(Protocol):
    execution_scope: str

    def observe(self) -> WorldState: ...
    def bind_owner(self) -> None: ...
    def begin(self, plan: PreparedPlan) -> None: ...
    def feedback(self) -> Feedback: ...
    def perform(self, action: Action, cancel: threading.Event, timeout_s: float,
                guard: Callable[[Feedback], None], on_sent: Callable[[dict], None]) -> Feedback: ...
    def stop(self, reason: str) -> dict: ...


class MockBackend:
    execution_scope = "simulation_only"

    def __init__(self, *, fault="none", action_delay_s=0.0, scene=None, vision=None,
                 source_order=None, target_order=None):
        if fault not in FAULTS:
            raise AgentError("invalid_request", f"Unknown mock fault: {fault}")
        self.fault = fault
        self.action_delay_s = number(action_delay_s, "action_delay_s", 0, 10)
        self._lock = threading.RLock()
        self._owner = None
        self._identity = Identity()
        self._tcp = (.25, .3, .4)
        self._open = False
        self._held = None
        self._entities = _fixture_entities(scene)
        if vision is not None and vision not in MOCK_VIEWS:
            raise AgentError("invalid_scene", "Unknown mock vision mode")
        self.vision = vision
        self._swap_pending = fault == "swap_once"
        if self._swap_pending and (not vision or sum(e.kind == "graspable" for e in self._entities) != 2):
            raise AgentError("invalid_scene", "swap_once requires a visual mock with two graspable objects")
        self.selection_orders = (source_order, target_order)
        for order in self.selection_orders:
            if order is not None and (order not in SURFACE_ORDERS or vision not in METRIC_MOCK_VIEWS):
                raise AgentError("invalid_scene", "A spatial tie breaker requires a metric mock view")
        self.appearances = {
            row["entity_id"]: (tuple(row["rgb"]), row.get("shape", "rectangle"))
            for row in (scene or {}).get("entities", []) if "rgb" in row
        }
        if vision and len(self.appearances) != len(self._entities):
            raise AgentError("invalid_scene", "Mock vision requires an explicit RGB color for every entity")
        self._robot_revision = self._scene_revision = 0
        self._sequence = 0
        self._aligned = self._supported = self._released = self._inside = self._stable = False
        self._plan = None
        self._fault_active = None
        self._pending_grasp = False
        self.virtual_time_s = 0.0
        self.commands: list[dict] = []

    def bind_owner(self) -> None:
        with self._lock:
            if self._owner is not None and self._owner != threading.get_ident():
                raise AgentError("owner_conflict", "Backend already has a command owner")
            self._owner = threading.get_ident()

    def _require_owner(self) -> None:
        if threading.get_ident() != self._owner:
            raise AgentError("owner_conflict", "Commands must run on the executor thread")

    def observe(self) -> WorldState:
        with self._lock:
            self._sequence += 1
            return WorldState("obs_" + uuid.uuid4().hex, time.monotonic(),
                              datetime.now(timezone.utc).isoformat(), self._sequence,
                              self._robot_revision, self._scene_revision, self._identity,
                              self._tcp, self._open, self._held, self._entities)

    def move_entity(self, entity_id: str, position_m: tuple) -> None:
        """Offline test fixture operation; never part of the agent tool surface."""
        if len(position_m) != 3:
            raise AgentError("invalid_request", "Expected three coordinates")
        position = tuple(number(v, "position_m", -10, 10) for v in position_m)
        with self._lock:
            if entity_id not in {e.entity_id for e in self._entities}:
                raise AgentError("unknown_entity", entity_id)
            self._entities = tuple(replace(e, position_m=position) if e.entity_id == entity_id else e
                                   for e in self._entities)
            self._scene_revision += 1

    def change_identity(self, **changes) -> None:
        with self._lock:
            self._identity = replace(self._identity, **changes)

    def before_visual_prepare(self) -> None:
        """Optional test disturbance between initial perception and the first recheck."""
        with self._lock:
            if not self._swap_pending:
                return
            a, b = [e for e in self._entities if e.kind == "graspable"]
            updated = {a.entity_id: b.position_m[:2], b.entity_id: a.position_m[:2]}
            self._entities = tuple(
                replace(e, position_m=(*updated[e.entity_id], e.position_m[2])) if e.entity_id in updated else e
                for e in self._entities
            )
            self._scene_revision += 1
            self._swap_pending = False

    def begin(self, plan: PreparedPlan) -> None:
        self._require_owner()
        with self._lock:
            self._plan = plan
            self._aligned = self._supported = self._released = self._inside = self._stable = False
            self._fault_active = None
            self._pending_grasp = False

    def feedback(self) -> Feedback:
        self._require_owner()
        with self._lock:
            self._sequence += 1
            if self._plan is not None:
                original = self._plan.world
                if self._identity != original.identity or self._scene_revision != original.scene_revision + int(self._released):
                    self._fault_active = "scene_changed_during_transfer"
            # A synthetic delayed detector produces evidence on its next sample.
            if self._pending_grasp:
                self._held = self._plan.request.object_id
                self._pending_grasp = False
                self._robot_revision += 1
            stamp = time.monotonic() - (5 if self.fault == "feedback_stale" else 0)
            return Feedback(self._sequence, stamp, self._tcp, self._open, self._held,
                            self._aligned, self._supported, self._released,
                            self._inside, self._stable, self._fault_active)

    def perform(self, action: Action, cancel: threading.Event, timeout_s: float,
                guard: Callable[[Feedback], None], on_sent: Callable[[dict], None]) -> Feedback:
        self._require_owner()
        deadline = time.monotonic() + timeout_s

        def check():
            if cancel.is_set():
                raise AgentError("cancelled", "Cancellation requested")
            if time.monotonic() >= deadline:
                raise AgentError("action_timeout", f"No completion before deadline: {action.name}")

        check()
        with self._lock:
            self.commands.append({"name": action.name, "kind": action.kind,
                                  "owner_thread": threading.get_ident(),
                                  "sent_monotonic_s": time.monotonic()})
            self._robot_revision += 1
        on_sent({"action": action.name})
        count = 100 if action.path else 5
        for i in range(1, count + 1):
            check()
            if self.fault == "motion_timeout" and action.name == "approach":
                while True:
                    cancel.wait(min(.005, max(0, deadline - time.monotonic())))
                    check()
            if self.action_delay_s:
                cancel.wait(min(self.action_delay_s / count, max(0, deadline - time.monotonic())))
            check()
            with self._lock:
                self.virtual_time_s += (action.path.duration_s if action.path else .2) / count
                if action.path:
                    sample = action.path.sample(action.path.duration_s * i / count)
                    endpoint = action.path.waypoints[-1]
                    self._tcp = endpoint if i == count and math.dist(sample, endpoint) < 1e-12 else sample
                    if self._held:
                        self._entities = tuple(replace(e, position_m=self._tcp) if e.entity_id == self._held else e
                                               for e in self._entities)
                if self.fault == "controller_error" and action.name == "approach":
                    self._fault_active = "synthetic_tracking_fault"
                if self.fault == "drop_during_transport" and action.path and action.require_hold and i >= count // 2:
                    self._held = None
            guard(self.feedback())  # Includes in-motion loss-of-grasp detection.
        with self._lock:
            request = self._plan.request
            obj = next(e for e in self._entities if e.entity_id == request.object_id)
            if action.kind == "open":
                self._open = True
            elif action.kind == "close":
                self._open = False
                if self._aligned and self.fault not in {"grasp_miss", "delayed_grasp_evidence"}:
                    self._held = self._plan.request.object_id
            elif action.kind == "release":
                target = None if isinstance(request, MotionRequest) else next(
                    e for e in self._entities if e.entity_id == request.target_id)
                self._open = True
                self._held = None
                self._released = True
                if self.fault == "target_miss":
                    x, y, z = obj.position_m
                    miss = (target.size_m[1] if target else 0) + obj.size_m[1]
                    obj = replace(obj, position_m=(x, y + miss, z))
                    self._entities = tuple(obj if e.entity_id == request.object_id else e for e in self._entities)
                self._inside = target is not None and inside(obj, target)
                self._stable = self._supported
                self._scene_revision += 1
            elif action.kind == "restore_gripper":
                self._open = self._plan.world.gripper_open
            if action.name == "approach":
                self._aligned = math.dist(self._tcp, obj.position_m) <= 1e-5
            if action.name == "place":
                self._supported = self.fault != "support_missing"
            if isinstance(request, MotionRequest) and action.path and action.require_hold:
                level = self._plan.world.entity(request.object_id).position_m[2]
                self._supported = self.fault != "support_missing" and abs(obj.position_m[2] - level) <= 1e-6
        result = self.feedback()
        if action.kind == "close" and self._aligned and self.fault == "delayed_grasp_evidence":
            self._pending_grasp = True
        return result

    def stop(self, reason: str) -> dict:
        """Synthetic stop only. Retains held objects; never opens on failure."""
        self._require_owner()
        with self._lock:
            self.commands.append({"name": "stop", "kind": "stop", "reason": reason,
                                  "owner_thread": threading.get_ident(),
                                  "sent_monotonic_s": time.monotonic()})
            return {"stop_confirmed": True, "validation_scope": "simulation_only",
                    "held_object_id": self._held}
