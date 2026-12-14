"""Offline, provenance-preserving candidate extraction; never auto-publishes.

Historical human-assisted demonstrations and mock runs can suggest recipes or
regression cases. Neither becomes a physically validated skill through import.
Absolute historical trajectories are deliberately absent from the products.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import tempfile

from .agent_contracts import AgentError, MOTION_ID, SKILL_ID, TERMINAL, digest, identifier


def write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".agent-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def timing_summary(events: list[dict], validation_scope="simulation_only") -> dict:
    gaps, command_gaps = [], []
    last_stage_end = last_command_end = None
    for event in events:
        stamp, kind = event["monotonic_s"], event["kind"]
        if kind == "stage_completed":
            last_stage_end = stamp
        elif kind == "stage_started" and last_stage_end is not None:
            gaps.append(stamp - last_stage_end)
            last_stage_end = None
        if kind == "command_returned":
            last_command_end = stamp
        elif kind == "command_sent" and last_command_end is not None:
            command_gaps.append(stamp - last_command_end)
            last_command_end = None

    def stats(values):
        ordered = sorted(values)
        return {"count": len(ordered), "max_s": max(ordered) if ordered else None,
                "p95_s": ordered[math.ceil(.95 * len(ordered)) - 1] if ordered else None,
                "median_s": ((ordered[(len(ordered)-1)//2] + ordered[len(ordered)//2]) / 2) if ordered else None}

    return {"validation_scope": validation_scope, "stage_transition_gaps": stats(gaps),
            "command_gaps_including_local_verification": stats(command_gaps),
            "executor_wall_s": events[-1]["monotonic_s"] - events[0]["monotonic_s"] if events else None,
            "mock_virtual_duration_s": events[-1]["mock_virtual_time_s"] - events[0]["mock_virtual_time_s"] if events and validation_scope == "simulation_only" else None,
            "interpretation": "Local executor scheduling within the stated scope; excludes uninstrumented model/operator time"}


class MemoryStore:
    def __init__(self, directory: Path | str):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)

    def import_file(self, path: Path | str) -> dict:
        path = Path(path).resolve()
        raw = path.read_bytes()
        try:
            episode = json.loads(raw)
        except (ValueError, UnicodeError):
            raise AgentError("invalid_episode", "Expected a JSON episode") from None
        return self.ingest(episode, {"path": str(path), "sha256": hashlib.sha256(raw).hexdigest()})

    def ingest(self, episode: dict, source: dict | None = None) -> dict:
        if not isinstance(episode, dict):
            raise AgentError("invalid_episode", "Episode must be an object")
        schema = episode.get("schema_version")
        if schema not in {"g1-episode-v1", "g1-actuator-episode-v1", "g1-demonstration-v1"}:
            raise AgentError("invalid_episode", "Unknown episode schema; annotate legacy logs before importing")
        episode_id = identifier(episode.get("episode_id"), "episode_id")
        scope = episode.get("validation_scope")
        if scope not in {"simulation_only", "hardware_observation_only", "fake_transport", "hardware_control"}:
            raise AgentError("invalid_episode", "Importer cannot certify physical validation")
        if episode.get("outcome") not in TERMINAL:
            raise AgentError("invalid_episode", "Only terminal episodes can enter memory")
        interventions = episode.get("human_interventions")
        if not isinstance(interventions, list):
            raise AgentError("invalid_episode", "human_interventions must be explicit, including an empty list")
        if schema in {"g1-episode-v1", "g1-actuator-episode-v1"}:
            if schema == "g1-episode-v1" and scope != "simulation_only":
                raise AgentError("invalid_episode", "This runtime episode format is simulation-only")
            task, plan, events = episode.get("task", {}), episode.get("plan", {}), episode.get("events", [])
            if (not isinstance(task, dict) or not isinstance(plan, dict) or not isinstance(events, list)
                    or not events or any(not isinstance(e, dict) for e in events)
                    or task.get("status") != episode["outcome"]):
                raise AgentError("invalid_episode", "Missing matching task result or event evidence")
            if episode["outcome"] == "completed" and (task.get("task_verified") is not True or
                                                        not any(e.get("kind") == "task_verified" for e in events)):
                raise AgentError("invalid_episode", "Completed task lacks result evidence")
            skill_id, identity = plan.get("request", {}).get("skill_id"), plan.get("identity")
            stages = [{"stage": e["data"]["stage"], "evidence_event_seq": e["seq"]}
                      for e in events if e.get("kind") == "stage_completed"]
            failures = [{"stage": task.get("stage"), "error": task["error"]}] if task.get("error") else []
            timing = timing_summary(events, scope)
        else:
            skill_id, identity = episode.get("skill_id"), episode.get("identity")
            stages, failures, timing = episode.get("stage_annotations"), episode.get("failure_cases"), episode.get("timing")
            if not episode.get("source_evidence") or not isinstance(stages, list) or not isinstance(failures, list):
                raise AgentError("invalid_episode", "Demonstration requires source evidence, annotations and failure cases")
        if (skill_id not in {SKILL_ID, MOTION_ID, "g1.sequence.left.v1", "g1.sequence.right.v1"}
                or (skill_id == MOTION_ID and (scope != "simulation_only" or schema != "g1-episode-v1"))
                or not isinstance(identity, dict) or not identity):
            raise AgentError("invalid_episode", "Missing supported skill/version and model/calibration identity")
        try:
            fingerprint = digest(episode)
        except (ValueError, TypeError):
            raise AgentError("invalid_episode", "Episode must contain finite JSON values") from None
        candidate = {"schema_version": "g1-memory-v1", "memory_id": "candidate_" + fingerprint[:24],
                     "revision": 1, "status": "candidate", "skill_id": skill_id,
                     "validation_scope": scope, "hardware_execution_ready": False,
                     "identity": identity, "episode_id": episode_id,
                     "source": source or {"canonical_episode_sha256": fingerprint},
                     "source_evidence": episode.get("source_evidence", []),
                     "human_interventions": interventions, "stage_annotations": stages,
                     "failure_cases": failures, "timing": timing,
                     "recipe_candidate": {
                         "goal": "place_object_inside_container_and_withdraw",
                         "stage_dependencies": [
                             {"stage": "approach", "requires": ["fresh_bound_scene", "empty_gripper"]},
                             {"stage": "close_and_verify", "requires": ["grasp_pose_reached", "alignment_verified"]},
                             {"stage": "lift_and_transport", "requires": ["grasp_verified"]},
                             {"stage": "place_and_support", "requires": ["object_still_held"]},
                             {"stage": "release", "requires": ["object_supported"]},
                             {"stage": "withdraw_and_verify", "requires": ["release_verified"]}],
                         "geometry_policy": "Recompute from current object/container poses; no absolute trajectory replay"},
                     "validation": {"imported_episode_count": 1,
                                    "reported_outcome": episode["outcome"],
                                    "object_task_success": episode.get("task", {}).get("object_task_success"),
                                    "physical_validation_trials": 0,
                                    "human_assisted": bool(interventions),
                                    "promotion": "Requires separate scoped evaluation; import never promotes"}}
        if skill_id == MOTION_ID:
            recipe = candidate["recipe_candidate"]
            recipe["goal"] = "follow_relative_path_and_release"
            recipe["stage_dependencies"][2:4] = [
                {"stage": "follow_path", "requires": ["grasp_verified", "checked_path"]},
                {"stage": "check_support", "requires": ["motion_step", "object_still_held"]}]
            recipe["geometry_policy"] = "Recompute XYZ increments and support from a fresh scene. No replay."
        elif episode.get("plan", {}).get("request", {}).get("relation") in ("left_of", "right_of"):
            candidate["recipe_candidate"]["goal"] = "place_beside_landmark_and_withdraw"
        if schema == "g1-actuator-episode-v1" and not episode.get("plan", {}).get("manipulation"):
            candidate["recipe_candidate"] = {"goal": "finite_actuator_sequence",
                "stage_dependencies": [{"stage": s["stage"], "requires": ["fresh_actuator_feedback"]} for s in stages],
                "geometry_policy": "Replan from measured current state; actuator completion does not establish an object-task recipe"}
        path = self.directory / (candidate["memory_id"] + ".json")
        if path.exists():
            return json.loads(path.read_text())
        write_json(path, candidate)
        return candidate

    def search(self, skill_id: str, validation_scope: str = "simulation_only", identity: dict | None = None) -> list[dict]:
        identifier(skill_id, "skill_id")
        if validation_scope not in {"simulation_only", "hardware_observation_only", "fake_transport", "hardware_control"}:
            raise AgentError("invalid_request", "Unknown memory scope")
        matches = []
        for path in sorted(self.directory.glob("candidate_*.json")):
            value = json.loads(path.read_text())
            if (value["skill_id"] == skill_id and value["validation_scope"] == validation_scope
                    and (identity is None or value["identity"] == identity)):
                matches.append(value)
        return matches


def evaluate_episodes(episodes: list[dict]) -> dict:
    """Keep actuator completion, object success and physical evidence separate."""
    groups = {}
    seen = set()
    for episode in episodes:
        if not isinstance(episode, dict) or episode.get("outcome") not in TERMINAL:
            raise AgentError("invalid_episode", "Evaluation requires terminal episodes")
        fingerprint = digest(episode)
        if fingerprint in seen:
            continue
        seen.add(fingerprint)
        task, plan = episode.get("task", {}), episode.get("plan", {})
        scope = episode.get("validation_scope")
        if scope not in {"simulation_only", "hardware_observation_only", "fake_transport", "hardware_control"}:
            raise AgentError("invalid_episode", "Unsupported validation scope")
        skill = plan.get("request", {}).get("skill_id", episode.get("skill_id"))
        identity = plan.get("identity", episode.get("identity"))
        if not skill or not identity:
            raise AgentError("invalid_episode", "Skill and calibration/model identity required")
        key = digest([scope, skill, identity])
        group = groups.setdefault(key, {"validation_scope": scope, "skill_id": skill, "identity": identity,
                    "episodes": 0, "completed": 0, "verified_object_successes": 0, "object_outcome_unknown": 0,
                    "human_assisted_episodes": 0, "interventions": 0, "failures": {}, "timing": [],
                    "regression_cases": [], "physical_validation_trials": 0})
        group["episodes"] += 1
        group["completed"] += int(episode["outcome"] == "completed")
        success = task.get("object_task_success")
        if scope == "simulation_only" and success is None:
            success = task.get("task_verified") if task.get("status") == "completed" else None
        group["verified_object_successes"] += int(success is True and task.get("task_verified") is True)
        group["object_outcome_unknown"] += int(success is None)
        interventions = episode.get("human_interventions")
        if not isinstance(interventions, list):
            raise AgentError("invalid_episode", "Human interventions must be explicit")
        group["human_assisted_episodes"] += int(bool(interventions))
        group["interventions"] += len(interventions)
        error = task.get("error")
        if error:
            code = error["code"]
            group["failures"][code] = group["failures"].get(code, 0) + 1
            group["regression_cases"].append({"episode_id": episode["episode_id"], "failure_code": code,
                                            "stage": task.get("stage"), "expected": "fail_without_false_success"})
        if episode.get("events"):
            group["timing"].append(timing_summary(episode["events"], scope))
    return {"schema_version": "g1-evaluation-v1", "groups": list(groups.values()),
            "unique_episodes": len(seen), "automatic_promotion": False,
            "interpretation": "Do not pool simulation, fake transport and historical human annotations into hardware success rates"}
