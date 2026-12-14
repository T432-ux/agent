"""Policy boundary: an already-resolved semantic intent selects a skill.

The offline policy is deterministic. GPT/RPent can supply the same intent or
call the fixed tool facade later; no model client is instantiated here.
"""
from __future__ import annotations

import re
import unicodedata

from .agent_contracts import AgentError, PLACEMENT_RELATIONS, SKILL_ID, Constraints, fields, identifier


def scene_roles(observation: dict) -> dict:
    """Return registered entities only. Optical candidates are not scene tracks."""
    objects, targets = [], []
    for entity in observation["entities"]:
        name = identifier(entity["entity_id"], "entity_id")
        if entity["kind"] in ("graspable", "object"):
            objects.append(name)
        elif entity["kind"] == "container":
            targets.append(name)
    if len(set(objects + targets)) != len(objects) + len(targets):
        raise AgentError("ambiguous_intent", "Scene IDs must be unique across roles")
    result = {"observation_id": observation["observation_id"], "object_ids": objects, "target_ids": targets,
              "validation_scope": observation["validation_scope"], "can_command": observation.get("can_command", False),
              "hardware_execution_ready": False}
    if result["validation_scope"] == "simulation_only":
        labels = {e["entity_id"]: list(e["aliases"]) for e in observation["entities"] if e.get("aliases")}
        if labels:
            result["aliases"] = labels
    return result


def _words(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _mentioned(text, label):
    # IDs are complete tokens, including embedded punctuation. Han characters need no surrounding spaces.
    token = _words(label)
    if not token:
        return False
    left = r"(?<![a-z0-9_])(?<![a-z0-9][.-])" if token[0].isascii() else ""
    right = r"(?![a-z0-9_]|[.-][a-z0-9])" if token[-1].isascii() else ""
    return bool(re.search(left + re.escape(token) + right, text))


def _generic_role(text, role, entity_id):
    """Conservative noun phrases for the text-only mock. A modifier cannot be dropped."""
    nouns = ("object", "item", "piece", "thing") if role == "object_id" else ("container", "receptacle")
    # A descriptive ID may end in an unqualified category noun.
    suffix = _words(entity_id).rsplit("_", 1)[-1]
    if "_" in entity_id and suffix.isalpha() and len(suffix) >= 3:
        nouns += (suffix,)
    english = (r"(?:^|\b(?:the|a|an|one|its|that|this|any)\s+)"
               r"(?:(?:sole|only|single|movable|graspable|available)\s+)*"
               r"(?:" + "|".join(map(re.escape, nouns)) + r")\b")
    location = r"(?:桌上|桌面上?|场景中|画面中|这里|眼前)的"
    chinese = (rf"(?:^|把|将|上|个|件|唯一的?|拿起|{location})(?:(?:可抓取?|可移动|能抓取|能拿起(?:来)?)的?)?"
               r"(?:物体|物品|物块|物件|东西|物)" if role == "object_id"
               else rf"(?:^|进|到|入|上|个|唯一的?|{location})(?:容器|收纳盒|盒子)")
    return bool(re.search(english, text) or re.search(chinese, text))


def _positive_clauses(instruction):
    # A fallback such as "do not use another container" cannot authorize a destination.
    text = _words(" , ".join(instruction.splitlines()))
    clauses = re.split(r"[，,。；;!?！？]|(?<![a-z0-9])\.|\.(?![a-z0-9])", text)
    excluded = re.compile(
        r"\b(?:if|unless|otherwise|never|without|avoid|except|not|don't|cannot)\b"
        r"|如果|若|否则|不要|不得|不许|不能|禁止|找不到|不存在|别动|请勿|排除")
    # Qualifiers after a complete positive request cannot grant additional references.
    prefixes = (re.split(r"\b(?:without|and do not|but not)\b", part, 1)[0] for part in clauses)
    return " , ".join(part.strip() for part in prefixes if not excluded.search(part))


# Vocabulary mirrors the public color_hint palette. This check has no access to
# private scene IDs, goal files, expected paths, or registered motion commands.
_COLOR_NAMES = {
    "黑色": "black", "白色": "white", "灰色": "gray", "棕色": "brown",
    "红色": "red", "橙色": "orange", "黄色": "yellow", "绿色": "green",
    "青色": "cyan", "蓝色": "blue", "紫色": "purple", "粉色": "pink",
}
_COLOR = re.compile(
    r"(?<![a-z0-9_])(?:" + "|".join(_COLOR_NAMES.values()) + r")(?![a-z0-9_])|"
    + "|".join(_COLOR_NAMES))
_CONTAINER = re.compile(r"\s*(?:的?(?:盒子?|容器|收纳盒)|(?:container|box|bin|receptacle)\b)")
_GRASPABLE = re.compile(r"\s*(?:的?(?:物体|物块|滑块|物品|物件)|(?:object|block|piece|part|slider|item)\b)")
_LENGTH_MM = re.compile(r"(?<![\d.,])([1-9]\d{0,5})\s*(?:mm\b|millimet(?:er|re)s?\b|毫米)")
_ONE_GRASP = re.compile(r"\b(?:one|single|same)\s+(?:continuous\s+)?(?:grasp|grip)\b"
                        r"|一次抓取|只抓一次|同一次抓握|一次抓握")


def requests_vertical_order(instruction: str) -> bool:
    """Choose observation detail only. Always present both extrema or neither to the model."""
    text = _words(instruction)
    return bool(re.search(
        r"\b(?:highest|lowest|higher|uppermost|lowermost|tallest|shortest|taller|shorter|elevation)\b"
        r"|\blower\s+(?:top|visible|piece|one|surface|object|item|block|of)\b"
        r"|\b(?:top surfaces?|vertical order|z[- ](?:axis|coordinate|value)s?)\b"
        r"|\b(?:compare|rank|order|sort)\b.{0,50}\bheights?\b"
        r"|顶面|上表面|高低|高度差|(?:最|更|较|偏)[高低矮]|[高低]于|按高度|比较高度|z\s*(?:坐标|值)", text))


def single_grasp_requirements(instruction: str) -> dict | None:
    """Lower bounds on the entries of one explicitly indivisible path.

    Do not infer directions, ordering, distances, the source or the landmark.
    Leave multi-grasp and conditional scopes to the planner.
    """
    text = _positive_clauses(instruction)
    if len(_ONE_GRASP.findall(text)) != 1 or re.search(
            r"\b(?:either|or|up to|at most|at least|within|tolerance|another|regrasp|second grasp|"
            r"place|store|release then)\b|或|至少|最多|不超过|误差|以内|另一个|重新抓|松开后|放入|放进", text):
        return None
    distances = len(_LENGTH_MM.findall(text))
    align = bool(re.search(r"\b(?:align\w*|match\w*)\b|对齐|坐标(?:相同|一致)", text))
    if distances + align < 2:
        return None
    return {"min_distance_entries": distances, "needs_alignment": align}


def visual_conflict(instruction: str, objects: list[dict]) -> dict | None:
    """Report contradictions in a described mock view, never select a ref or infer a plan.

    Only explicit appearances are checked. An alternative is not a conjunction.
    A single stated travel larger than both available directions is a warning;
    the executor independently checks the path actually requested by the planner.
    """
    text = _positive_clauses(re.sub(r"\bonly if\b", ", if", instruction, flags=re.I))
    if re.search(r"\b(?:or|either)\b|或", text):
        return None
    colors = set()
    for match in _COLOR.finditer(text):
        color = _COLOR_NAMES.get(match[0], match[0])
        colors.add(color)
        tail = text[match.end():]
        role = ("container" if _CONTAINER.match(tail) else
                "graspable" if _GRASPABLE.match(tail) else None)
        if not any(row.get("color_hint") == color and (not role or row["role"] == role) for row in objects):
            return {"code": "unmatched_appearance", "color": color, "role": role or "any"}
    lengths = _LENGTH_MM.findall(text)
    sources = [row for row in objects if row["role"] == "graspable" and row.get("color_hint") in colors]
    if len(colors) == len(sources) == len(lengths) == 1 and sources[0].get("guide_max_mm"):
        limit = max(sources[0]["guide_max_mm"].values())
        if int(lengths[0]) > limit:
            return {"code": "check_travel", "requested_mm": int(lengths[0]), "max_either_way_mm": limit}
    return None


def grounded_roles(instruction: str, roles: dict) -> dict:
    """Require positive name or role evidence in a non-interactive, text-only mock task.

    This checks whether a proposed binding has textual support. It never chooses an action,
    ranks candidates or reads an offline goal. Unsupported wording needs clarification.
    """
    if roles.get("validation_scope") != "simulation_only" or not isinstance(instruction, str):
        raise AgentError("unsupported_scope", "Text role checks require a simulated task")
    text = _positive_clauses(instruction)
    labels = roles.get("aliases", {})
    matched = {}
    for role in ("object_id", "target_id"):
        candidates = roles[role + "s"]
        named = [key for key in candidates if any(
            _mentioned(text, label) for label in (key, key.replace("_", " "), *labels.get(key, ())))]
        matched[role] = named or [key for key in candidates if _generic_role(text, role, key)]
    return matched


def resolve_intent(intent: dict, observation: dict) -> dict:
    fields(intent, {"task", "constraints"}, {"object_id", "target_id", "relation"})
    if intent["task"] != "pick_and_place":
        raise AgentError("unsupported_intent", "Only pick_and_place is registered")
    Constraints.from_dict(intent["constraints"])
    roles = scene_roles(observation)
    relation = intent.get("relation", "inside")
    if relation not in PLACEMENT_RELATIONS:
        raise AgentError("invalid_request", "Unknown placement relation")
    if relation != "inside":
        if roles["validation_scope"] != "simulation_only":
            raise AgentError("unsupported_intent", "Relative placement is only available in simulation")
        roles["target_ids"] = roles["target_ids"] + roles["object_ids"]
    selected = {}
    for name in ("object_id", "target_id"):
        available = [key for key in roles[name + "s"] if key != selected.get("object_id")]
        if name in intent:
            selected[name] = identifier(intent[name], name)
        elif len(available) == 1 and roles["validation_scope"] == "simulation_only":
            selected[name] = available[0]
        if selected.get(name) not in available:
            raise AgentError("ambiguous_intent", f"Select an explicit {name} from the current role candidates")
    return {"skill_id": SKILL_ID, **selected, **({"relation": relation} if relation != "inside" else {}),
            "observation_id": observation["observation_id"], "constraints": intent["constraints"]}


def demo_intent() -> dict:
    return {"task": "pick_and_place",
            "constraints": {"allowed_parts": ["left_arm", "left_gripper"], "return_to_start": True}}


def bread_demo_intent() -> dict:
    return dict(demo_intent(), object_id="bread", target_id="green_box")
