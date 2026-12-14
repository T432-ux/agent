"""Relative held-object paths for the Cartesian simulator. No hardware or model dependencies."""
from __future__ import annotations

import math

from .agent_contracts import AgentError, Entity, MotionRequest, WorldState
from .agent_placement import TOLERANCE_M


def _intersects(start, end, moving: Entity, obstacle: Entity) -> bool:
    """Slab test for the swept box. Two-knot quintics trace a straight segment."""
    enter, leave = 0., 1.
    for i in range(3):
        radius = (moving.size_m[i] + obstacle.size_m[i])/2
        offset = obstacle.position_m[i] - start[i]
        velocity = end[i] - start[i]
        if abs(velocity) < 1e-12:
            if abs(offset) > radius:
                return False
        else:
            a, b = (offset - radius)/velocity, (offset + radius)/velocity
            enter, leave = max(enter, min(a, b)), min(leave, max(a, b))
            if enter > leave:
                return False
    return True


def _alignment_checks(world, request, step, position):
    """An alignment stays in force until the next commanded move on that axis."""
    for rule in request.alignments:
        axis = "xy".index(rule.axis)
        if rule.step <= step and not any(move[axis] for move in request.moves_mm[rule.step:step]):
            target = world.entity(rule.landmark_id).position_m[axis]
            error = abs(position[axis] - target)
            yield {"step": rule.step, "axis": rule.axis, "landmark_id": rule.landmark_id,
                   "target_m": target, "error_m": error, "verified": error <= TOLERANCE_M + 1e-10}


def motion_points(world: WorldState, request: MotionRequest):
    """Resolve all increments before any dispatch. Never silently clip a model request."""
    obj = world.entity(request.object_id)
    if obj.kind != "graspable":
        raise AgentError("invalid_target", "Choose a graspable source")
    points = [obj.position_m]
    total = [0, 0, 0]
    for step, delta in enumerate(request.moves_mm, 1):
        total = [a+b for a, b in zip(total, delta)]
        end = tuple(x + d/1000 for x, d in zip(obj.position_m, total))
        # Use registered centers only as an independent veto, never to correct the RGB-D estimate.
        if any(not check["verified"] for check in _alignment_checks(world, request, step, end)):
            raise AgentError("uncertain_alignment",
                             f"Move {step} cannot confirm the measured alignment. No motion was sent.")
        if obj.guide:
            axis = "xy".index(obj.guide.axis)
            lo, hi = obj.guide.limits_m
            if (any(d for i, d in enumerate(delta) if i != axis)
                    or not lo-1e-10 <= end[axis] <= hi+1e-10):
                raise AgentError("constrained_motion",
                                 f"Move {step} violates the {obj.guide.axis} guide or its travel limits")
        if any(other.entity_id != obj.entity_id and _intersects(points[-1], end, obj, other)
               for other in world.entities):
            raise AgentError("blocked_path", f"Move {step} intersects another object. No motion was sent.")
        points.append(end)
    return points


def motion_evidence(initial: WorldState, current: WorldState, request: MotionRequest, expected, *, step, held):
    """Measure the moved body independently of the actuator pose at each corner and after release."""
    original = initial.entity(request.object_id)
    observed = current.entity(request.object_id)
    untouched = {e.entity_id: e for e in initial.entities if e != original} == {
        e.entity_id: e for e in current.entities if e != observed}
    distance = math.dist(observed.position_m, expected)
    correct_hold = current.held_object_id == (original.entity_id if held else None)
    checks = list(_alignment_checks(current, request, step, observed.position_m))
    return {
        "start_m": list(original.position_m), "expected_m": list(expected),
        "measured_m": list(observed.position_m), "error_m": distance,
        "unchanged_others": untouched, "held": current.held_object_id == original.entity_id,
        **({"alignments": checks} if checks else {}),
        "verified": (distance <= TOLERANCE_M and correct_hold and untouched
                     and all(check["verified"] for check in checks)
                     and initial.identity == current.identity and observed.size_m == original.size_m
                     and observed.kind == original.kind and original.guide == observed.guide),
    }
