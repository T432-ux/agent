"""Private, deterministic disturbances at visual prechecks in the tabletop simulator."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, replace
from pathlib import Path

from .agent_backend import MockBackend, _fixture_entities
from .agent_contracts import AgentError, Entity, fields, identifier
from .agent_memory import write_json

SCHEMA = "g1-mock-scenario-v1"


@dataclass(frozen=True)
class _Change:
    after_releases: int
    removed: frozenset[str]
    positions: dict[str, tuple[float, float, float]]
    added: tuple[Entity, ...]
    appearances: dict[str, tuple[tuple[int, int, int], str]]


def _scene(rows: list[dict]) -> dict:
    return {"schema_version": "g1-mock-scene-v1", "entities": rows}


def _compile(rows: list[dict], changes: list[dict]) -> Iterator[_Change]:
    """Validate the entire schedule before the executor can issue any commands."""
    if not isinstance(changes, list) or len(changes) > 64 or len(rows) > 12:
        raise AgentError("invalid_scene", "Use up to 64 changes and 12 visible objects")
    active = {row["entity_id"]: row for row in rows}
    known = set(active)
    previous = 0
    for change in changes:
        fields(change, {"after_releases"}, {"positions_m", "add", "remove"})
        count = change["after_releases"]
        moves, removed, added = (change.get("positions_m", {}), change.get("remove", []), change.get("add", []))
        if (
            type(count) is not int
            or count < previous
            or not isinstance(moves, dict)
            or not isinstance(removed, list)
            or not isinstance(added, list)
            or not (moves or removed or added)
        ):
            raise AgentError("invalid_scene", "Expected ordered release counts and nonempty edits")
        previous = count
        for key in removed:
            if identifier(key, "remove") not in active or key in moves:
                raise AgentError("invalid_scene", "Can only remove a present object once, without moving it")
            del active[key]
        for key, position in moves.items():
            if key not in active:
                raise AgentError("invalid_scene", "Can only move a present object")
            active[key] = dict(active[key], position_m=position)
        updated = _fixture_entities(_scene([*active.values(), *added]))
        if len(updated) > 12:
            raise AgentError("invalid_scene", "Use up to twelve visible objects")
        appearances = {}
        for row in added:
            key = row["entity_id"]
            if key in known or "rgb" not in row:
                raise AgentError("invalid_scene", "Added objects require new IDs and RGB colors")
            known.add(key)
            active[key] = row
            appearances[key] = (tuple(row["rgb"]), row.get("shape", "rectangle"))
        # Do not restore the fixture's original pose for objects moved by the agent.
        yield _Change(
            after_releases=count,
            removed=frozenset(removed),
            positions={e.entity_id: e.position_m for e in updated if e.entity_id in moves},
            added=tuple(e for e in updated if e.entity_id in appearances),
            appearances=appearances,
        )


class ScenarioBackend(MockBackend):
    """Apply at most one edit per recheck. No scenario state is a planner tool."""

    def __init__(self, *, scene, vision, fault="none", **options):
        fields(scene, {"schema_version", "entities", "changes"})
        if scene["schema_version"] != SCHEMA or not vision or fault != "none":
            raise AgentError("invalid_scene", "A scenario requires mock vision without other faults")
        super().__init__(scene=_scene(scene["entities"]), vision=vision, **options)
        self._changes = list(_compile(scene["entities"], scene["changes"]))
        self._next = 0
        self._checks = []

    def before_visual_prepare(self) -> None:
        with self._lock:
            count = sum(c["kind"] == "release" for c in self.commands)
            record = {
                "after_releases": count,
                "command_count": len(self.commands),
                "before": self.observe().to_dict(),
            }
            self._checks.append(record)
            if self._next == len(self._changes) or self._changes[self._next].after_releases != count:
                return
            if self._held is not None:
                raise AgentError("invalid_scene", "Cannot disturb a grasp in progress")
            edit = self._changes[self._next]
            self._entities = (
                tuple(
                    replace(e, position_m=edit.positions[e.entity_id]) if e.entity_id in edit.positions else e
                    for e in self._entities
                    if e.entity_id not in edit.removed
                )
                + edit.added
            )
            for key in edit.removed:
                del self.appearances[key]
            self.appearances.update(edit.appearances)
            self._scene_revision += 1
            record.update(change_index=self._next, after=self.observe().to_dict())
            self._next += 1

    def save_log(self, path: Path) -> None:
        with self._lock:
            write_json(
                path,
                {
                    "schema_version": "g1-mock-checks-v1",
                    "checks": self._checks,
                    "commands": self.commands,
                    "final": self.observe().to_dict(),
                },
            )
