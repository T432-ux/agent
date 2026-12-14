"""Object-independent placement predicates for the Cartesian tabletop simulator."""
from __future__ import annotations

from .agent_contracts import AgentError, Entity, SkillRequest, WorldState


SIDE_GAP_M = .03
TOLERANCE_M = .002


def _clear(world, source, center, *, container=None):
    return all(
        row.entity_id in (source.entity_id, container) or
        any(abs(center[i] - row.position_m[i]) >= (source.size_m[i] + row.size_m[i])/2
            for i in (0, 1))
        for row in world.entities
    )


def placement_point(world: WorldState, request: SkillRequest) -> tuple[float, float, float]:
    """Compile a relation between registered entities into a mock Cartesian endpoint."""
    obj, target = world.entity(request.object_id), world.entity(request.target_id)
    if obj.kind != "graspable" or obj.entity_id == target.entity_id:
        raise AgentError("invalid_target", "Select a graspable object and a different landmark")
    if obj.guide is not None:
        raise AgentError("constrained_motion", "A guided object cannot be lifted. Use act along its registered axis.")
    if request.relation == "inside":
        if target.kind != "container" or any(a >= b for a, b in zip(obj.size_m, target.size_m)):
            raise AgentError("invalid_target", "Expected a container with space for the object")
        if not _clear(world, obj, target.position_m, container=target.entity_id):
            raise AgentError("occupied_destination", "The destination center is occupied")
        return target.position_m
    if request.relation not in ("left_of", "right_of"):
        raise AgentError("invalid_target", "Unsupported placement relation")
    direction = -1 if request.relation == "left_of" else 1
    distance = (obj.size_m[0] + target.size_m[0])/2 + SIDE_GAP_M
    point = (target.position_m[0] + direction*distance, target.position_m[1], obj.position_m[2])
    if not _clear(world, obj, point):
        raise AgentError("occupied_destination", "The requested tabletop location is occupied")
    return point


def inside(obj: Entity, target: Entity) -> bool:
    return target.kind == "container" and all(
        abs(x - y) + a/2 <= b/2 for x, y, a, b in zip(
            obj.position_m, target.position_m, obj.size_m, target.size_m)
    )


def placement_evidence(initial: WorldState, current: WorldState, request: SkillRequest) -> dict:
    """Check actual extents, relative order and non-selected objects without replaying the plan."""
    obj, target = current.entity(request.object_id), current.entity(request.target_id)
    untouched = {e.entity_id: e for e in initial.entities if e.entity_id != obj.entity_id} == {
        e.entity_id: e for e in current.entities if e.entity_id != obj.entity_id}
    offset = [a-b for a, b in zip(obj.position_m, target.position_m)]
    edge_gap = abs(offset[0]) - (obj.size_m[0] + target.size_m[0])/2
    if request.relation == "inside":
        satisfied = inside(obj, target) and _clear(current, obj, obj.position_m, container=target.entity_id)
    else:
        satisfied = (
            (offset[0] < 0 if request.relation == "left_of" else offset[0] > 0)
            and abs(edge_gap - SIDE_GAP_M) <= TOLERANCE_M and abs(offset[1]) <= TOLERANCE_M
            and abs(obj.position_m[2] - initial.entity(obj.entity_id).position_m[2]) <= TOLERANCE_M
            and _clear(current, obj, obj.position_m)
        )
    return {
        "relation": request.relation, "position_m": list(obj.position_m),
        "target_position_m": list(target.position_m), "relative_xyz_m": offset,
        "unchanged_others": untouched, "relation_satisfied": satisfied,
        "verified": satisfied and untouched and current.held_object_id is None,
    }
