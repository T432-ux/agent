"""Policy boundary: an already-resolved semantic intent selects a skill.

The offline policy is deterministic. GPT/RPent can supply the same intent or
call the fixed tool facade later; no model client is instantiated here.
"""
from __future__ import annotations

from .agent_contracts import AgentError, SKILL_ID, Constraints, fields, identifier


def resolve_intent(intent: dict, observation: dict) -> dict:
    fields(intent, {"task", "object_id", "target_id", "constraints"})
    if intent["task"] != "pick_and_place":
        raise AgentError("unsupported_intent", "Only pick_and_place is registered")
    Constraints.from_dict(intent["constraints"])
    for name in ("object_id", "target_id"):
        identifier(intent[name], name)
    available = {e["entity_id"] for e in observation["entities"]}
    if intent["object_id"] not in available or intent["target_id"] not in available:
        raise AgentError("ambiguous_intent", "Resolve object and target against the current scene")
    return {"skill_id": SKILL_ID, "object_id": intent["object_id"], "target_id": intent["target_id"],
            "observation_id": observation["observation_id"], "constraints": intent["constraints"]}


def bread_demo_intent() -> dict:
    return {"task": "pick_and_place", "object_id": "bread", "target_id": "green_box",
            "constraints": {"allowed_parts": ["left_arm", "left_gripper"], "return_to_start": True}}
