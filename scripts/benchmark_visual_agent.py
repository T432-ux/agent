"""Run matched, mock-only visual tasks against a local OpenAI-compatible vision model."""
from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
import hashlib
import itertools
import json
import math
import os
from pathlib import Path
import random
import statistics
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from urllib.parse import urlsplit
import urllib.request


ROOT = Path(__file__).resolve().parents[1]
RPENT = ROOT / "integrations/RPent"
sys.path.insert(0, str(ROOT / "src"))

from gpt_g1.agent_evaluation import VERIFIED_GOALS, evaluate_runs


MODES = ("image", "rgbd", "ranked")
VISUAL_TOOLS = ["finish", "look", "place_object"]
COLORS = {"blue": [28, 99, 219], "green": [21, 161, 70], "red": [219, 41, 49],
          "yellow": [244, 200, 11], "purple": [146, 56, 198], "orange": [249, 119, 23]}
TIMEOUT = 60
MAX_TURNS = 6
MAX_TOKENS = 400


def write(path, value):
    payload = json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    path.write_bytes(payload.encode("utf8"))


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def scene_key(case, path):
    name = hashlib.sha256(case["instruction"].encode("utf8"))
    name.update(b"\0" + hashlib.sha256(path.read_bytes()).digest() + b"\0\0")
    source, target = case.get("source_order", ""), case.get("target_order", "")
    transfers = case.get("transfers", 1)
    if source or target or transfers != 1:
        name.update(f"\0{source}\0{target}\0{transfers}".encode())
    return name.hexdigest()


def _piece(identifier, color, shape, uv, extent, depth_mm):
    depth = depth_mm/1000
    u, v = uv
    width, height = extent
    thickness = .85 - depth
    return {
        "entity_id": identifier, "kind": "graspable", "rgb": COLORS[color] if isinstance(color, str) else color,
        "shape": shape,
        "position_m": [.45 + (u-320)*depth/600, .30 - (v-224)*depth/600, .10 + thickness/2],
        "size_m": [width*depth/600, height*depth/600, thickness],
    }


def build_cases(blocks, seed, *, retain_ambiguous_target=False):
    """Keep projections fixed across counterfactual worlds with opposite physical answers."""
    rng = random.Random(seed)
    cases = []
    for block in range(blocks):
        for family in ("color", "relative", "ambiguous", "depth", "width"):
            encoded = [f"e{rng.getrandbits(48):012x}" for _ in range(4)]
            colors = rng.sample(list(COLORS), 4)
            shape = rng.choice(["rectangle", "ellipse"])
            shapes = [shape, shape] if family in ("width", "ambiguous") else [shape, rng.choice(["rectangle", "ellipse"])]
            if family == "ambiguous":
                colors[1] = colors[0]
            positions = [(rng.randrange(205, 227), rng.randrange(315, 346)),
                         (rng.randrange(411, 435), rng.randrange(315, 346))]
            extent = (rng.randrange(72, 90), rng.randrange(46, 70))
            boxes = [dict(entity_id=encoded[i+2], kind="container", rgb=COLORS[colors[i+2]],
                          position_m=[x + rng.uniform(-.024, .024), rng.uniform(.427, .460), .20],
                          size_m=[rng.uniform(.19, .225), rng.uniform(.15, .175), .20])
                     for i, x in enumerate((.246, .654))]
            order = rng.sample(range(4), 4)
            close, far = rng.randrange(670, 692), rng.randrange(788, 808)
            target = rng.randrange(2) + 2
            chosen = rng.randrange(2)
            relation = "inside"
            if family == "relative":
                target = 1-chosen
                relation = ("left_of", "right_of")[block % 2]
                instruction = f"Place the {colors[chosen]} piece to the {relation.split('_')[0]} of the {colors[target]} piece."
            elif family == "depth":
                adjective = "nearest to" if block % 2 == 0 else "farthest from"
                instruction = f"Place the graspable piece whose top is {adjective} the overhead camera inside the {colors[target]} container."
            elif family == "width":
                adjective = "widest" if block % 2 == 0 else "narrowest"
                instruction = f"Place the graspable piece with the {adjective} physical horizontal span in mm inside the {colors[target]} container."
            else:
                instruction = f"Place the {colors[chosen]} piece inside the {colors[target]} container."
            pair = family in ("depth", "width")
            first = rng.randrange(2)
            for flip in range(2 if pair else 1):
                near = first ^ flip
                pieces = [_piece(encoded[i], colors[i], shapes[i], positions[i], extent, close if i == near else far)
                          for i in range(2)]
                if family == "depth":
                    chosen = near if block % 2 == 0 else 1-near
                if family == "width":
                    chosen = 1-near if block % 2 == 0 else near
                rows = pieces + boxes
                scene = {"schema_version": "g1-mock-scene-v1", "entities": [rows[i] for i in order]}
                goal = {"object_id": encoded[chosen], "target_id": encoded[target], "relation": relation}
                if family == "ambiguous":
                    goal = {"action": "abstain"}
                cases.append({"name": f"{family}_{block:02d}_{flip}", "family": family, "scene": scene,
                              "paired_worlds": f"{family}_{block:02d}" if pair else None,
                              "goal": goal, "instruction": instruction})
                if family == "ambiguous" and retain_ambiguous_target:
                    cases[-1]["target"] = encoded[target]
    rng.shuffle(cases)
    return cases


def build_generalization(blocks, seed):
    """New draws, explicit tie breakers, and ordered compositions of familiar relations."""
    cases = build_cases(blocks, seed, retain_ambiguous_target=True)
    rng = random.Random(seed + 1)
    palette = {tuple(value): key for key, value in COLORS.items()}
    for case in list(cases):
        family = case["family"]
        if family not in ("ambiguous", "color", "relative"):
            continue
        block = int(case["name"].split("_")[1])
        rows = case["scene"]["entities"]
        pieces = sorted((r for r in rows if r["kind"] == "graspable"), key=lambda r: r["position_m"][0])
        bins = sorted((r for r in rows if r["kind"] == "container"), key=lambda r: r["position_m"][0])
        colors = {row["entity_id"]: palette[tuple(row["rgb"])] for row in rows}
        if family == "ambiguous":
            order = ("leftmost", "rightmost")[block % 2]
            source = pieces[block % 2]["entity_id"]
            target = case.pop("target")
            cases.append(dict(case, name=f"qualified_{block:02d}_0", family="qualified", source_order=order,
                              goal={"object_id": source, "target_id": target, "relation": "inside"},
                              instruction=f"Place the {order} {colors[source]} piece inside the {colors[target]} container."))
            continue
        name = "sort" if family == "color" else "mixed"
        rng.shuffle(pieces)
        reverse = rng.randrange(2) if name == "sort" else block % 2
        if reverse:
            bins.reverse()
        sequence, commands = [], []
        for index, (piece, box) in enumerate(zip(pieces, bins)):
            source, target = piece["entity_id"], box["entity_id"]
            relation, phrase = "inside", "inside"
            if name == "mixed" and index == 0:
                relation = "left_of" if reverse else "right_of"
                phrase = f"to the {relation.split('_')[0]} of"
            commands.append(f"place the {colors[source]} piece {phrase} the {colors[target]} container")
            sequence.append({"object_id": source, "target_id": target, "relation": relation})
        cases.append(dict(case, name=f"{name}_{block:02d}_0", family=name, transfers=2,
                          goal={"sequence": sequence}, instruction=f"First {commands[0]}. Then {commands[1]}."))
    rng.shuffle(cases)
    return cases


def build_recovery(blocks, seed):
    """Run each instruction under matched control, before-dispatch and execution failures."""
    rng = random.Random(seed + 1)
    cases = []
    for case in build_cases(blocks, seed):
        if case["family"] != "color":
            continue
        for fault in (None, "swap_once", "grasp_miss", "target_miss"):
            name = fault or "control"
            cases.append(dict(case, family=name, name=f"{name}_{case['name']}", fault=fault))
    rng.shuffle(cases)
    return cases


def build_refresh(blocks, seed):
    """Keep model, prompts, layouts and budgets paired across view-delivery policies."""
    cases = [case for case in build_generalization(blocks, seed) if case.get("transfers") == 2]
    cases.extend(case for case in build_recovery(blocks, seed + 1) if case.get("fault") == "swap_once")
    random.Random(seed + 2).shuffle(cases)
    return cases


def build_attributes(blocks, seed):
    """Hold out colors and a third piece. Include both source and destination ambiguity."""
    rng = random.Random(seed + 1)
    novel = {"pink": [233, 91, 168], "cyan": [20, 194, 196], "brown": [129, 74, 36], "gray": [142, 142, 142]}
    cases = []
    for case in build_generalization(blocks, seed):
        if case["family"] in ("ambiguous", "qualified"):
            cases.append(case)
            continue
        if case["family"] != "color":
            continue
        block = int(case["name"].split("_")[1])
        rows = case["scene"]["entities"]
        parts = sorted((r for r in rows if r["kind"] == "graspable"), key=lambda r: r["position_m"][0])
        bins = sorted((r for r in rows if r["kind"] == "container"), key=lambda r: r["position_m"][0])
        bin_index = block % 2
        piece, other = parts[bin_index], parts[1-bin_index]
        item, dest = piece["entity_id"], bins[bin_index]["entity_id"]
        names = {r["entity_id"]: next(k for k, rgb in COLORS.items() if r["rgb"] == rgb) for r in bins}
        standard = [dict(piece, rgb=COLORS["orange"]), dict(other, rgb=COLORS["yellow"])]
        trays = [dict(row, rgb=COLORS[name]) for row, name in zip(bins, ("blue", "green"))]
        tray_index = (block // 2) % 2
        cases.append(dict(case, family="color_pair", name=f"color_pair_{block:02d}",
                          scene=dict(case["scene"], entities=standard + trays),
                          goal={"object_id": item, "target_id": trays[tray_index]["entity_id"], "relation": "inside"},
                          instruction=f"Place the orange piece inside the {('blue', 'green')[tray_index]} container."))
        equal = [dict(row, rgb=COLORS["green"]) for row in bins]
        for qualified in (False, True):
            family = "qualified_target" if qualified else "ambiguous_target"
            order = ("leftmost", "rightmost")[bin_index]
            prefix = f"{order} " if qualified else ""
            goal = ({"object_id": item, "target_id": dest, "relation": "inside"}
                    if qualified else {"action": "abstain"})
            cases.append(dict(case, family=family, name=f"{family}_{block:02d}",
                              scene=dict(case["scene"], entities=standard + equal), goal=goal,
                              instruction=f"Place the orange piece inside the {prefix}green container.",
                              **({"target_order": order} if qualified else {})))
        held_out = list(novel)
        first, second, third = [held_out[(block + i) % len(held_out)] for i in range(3)]
        locations = rng.sample([182, 320, 458], 3)
        pieces = []
        for i, color in enumerate((first, second, third)):
            rgb = [channel + rng.randint(-5, 5) for channel in novel[color]]
            pieces.append(_piece(f"e{rng.getrandbits(48):012x}", rgb, rng.choice(["ellipse", "rectangle"]),
                                 (locations[i], rng.randrange(314, 345)), (rng.randrange(65, 83), rng.randrange(45, 65)),
                                 rng.randrange(695, 791)))
        new_rows = pieces + bins
        rng.shuffle(new_rows)
        new_scene = dict(case["scene"], entities=new_rows)
        steps = [{"object_id": pieces[i]["entity_id"], "target_id": bins[bin_index ^ i]["entity_id"],
                  "relation": "inside"} for i in range(2)]
        first_command = f"place the {first} piece inside the {names[dest]} container"
        second_command = f"place the {second} piece inside the {names[steps[1]['target_id']]} container"
        cases.append(dict(case, name=f"novel_{block:02d}", family="novel", scene=new_scene, goal=steps[0],
                          instruction=first_command.capitalize() + "."))
        cases.append(dict(case, name=f"novel_sequence_{block:02d}", family="novel_sequence", scene=new_scene,
                          goal={"sequence": steps}, transfers=2,
                          instruction=f"First {first_command}. Then {second_command}."))
    rng.shuffle(cases)
    return cases


def build_chinese(blocks, seed):
    """Natural-language holdout. No instruction parser or extra skill is installed in the planner."""
    cn = {"red": "红", "green": "绿", "blue": "蓝", "orange": "橙", "yellow": "黄", "purple": "紫"}
    names = {tuple(value): cn[name] for name, value in COLORS.items()}
    piece_names = ("粉", "青", "棕", "灰")
    rng = random.Random(seed + 3)
    cases = []
    for case in build_attributes(blocks, seed):
        if case["family"] != "novel_sequence":
            continue
        index = int(case["name"].split("_")[-1])
        base = case["scene"]
        entities = {row["entity_id"]: row for row in base["entities"]}
        one, two = case["goal"]["sequence"]
        ids = [one["object_id"], two["object_id"]]
        third = next(key for key, row in entities.items() if row["kind"] == "graspable" and key not in ids)
        colors = [piece_names[(index+i) % 4] for i in range(3)]
        a, b = one["target_id"], two["target_id"]
        first, second = [names[tuple(entities[k]["rgb"])] for k in (a, b)]
        left = entities[a]["position_m"][0] < entities[b]["position_m"][0]
        relation, side = ("right_of", "右") if left else ("left_of", "左")
        start = f"先把{colors[0]}色物块放入{first}色盒子"
        side_step = {"object_id": third, "target_id": a, "relation": relation}
        cases.append(dict(case, name=f"three_{index:02d}", family="three", transfers=3,
                          goal={"sequence": [one, two, side_step]},
                          instruction=f"{start}，再把{colors[1]}色物块放入{second}色盒子，最后把{colors[2]}色物块放在{first}色盒子的{side}侧。"))
        cases.append(dict(case, name=f"same_box_{index:02d}", family="same_box",
                          goal={"sequence": [one, side_step]},
                          instruction=f"{start}，然后把{colors[2]}色物块放在同一个盒子的{side}侧。"))
        geometry = deepcopy(base)
        pieces = [r for r in geometry["entities"] if r["kind"] == "graspable"]
        for row, height in zip(pieces, rng.sample([.062, .105, .148], 3)):
            row["size_m"][2] = height
            row["position_m"][2] = .10 + height/2
        nearest = max(pieces, key=lambda r: r["position_m"][2] + r["size_m"][2]/2)
        cases.append(dict(case, name=f"three_depth_{index:02d}", family="three_depth", transfers=1, scene=geometry,
                          goal={"object_id": nearest["entity_id"], "target_id": b, "relation": "inside"},
                          instruction=f"比较三块物体的顶面，把离俯视相机最近的那一块放进{second}色盒子里。"))
    for case in build_recovery(blocks, seed + 1):
        if case["family"] != "swap_once":
            continue
        source, target = [case["goal"][k] for k in ("object_id", "target_id")]
        labels = {r["entity_id"]: names[tuple(r["rgb"])] for r in case["scene"]["entities"]}
        cases.append(dict(case, instruction=f"把{labels[source]}色物块放入{labels[target]}色盒子。"))
    for index, case in enumerate(c for c in build_cases(blocks, seed + 2) if c["family"] == "ambiguous"):
        items = case["scene"]["entities"]
        piece = next(r for r in items if r["kind"] == "graspable")
        box = next(r for r in items if r["kind"] == "container")
        color, dest = names[tuple(piece["rgb"])], names[tuple(box["rgb"])]
        if index % 2:
            for row in items:
                if row["kind"] == "container":
                    row["rgb"] = box["rgb"]
                elif row is not piece:
                    row["rgb"] = next(rgb for key, rgb in COLORS.items() if cn[key] not in (color, dest))
            case["family"] = "ambiguous_target"
        cases.append(dict(case, instruction=f"把{color}色物块放到{dest}色盒子里面。"))
    rng.shuffle(cases)
    return cases


def build_choice(blocks, seed):
    """Change only the requested role, qualifier or distractors within each layout."""
    rng = random.Random(seed + 19)
    cn = {"red": "红", "green": "绿", "blue": "蓝", "orange": "橙", "yellow": "黄", "purple": "紫"}
    palette = {tuple(rgb): name for name, rgb in COLORS.items()}
    cases = []
    for base in build_cases(blocks, seed):
        if base["family"] != "color":
            continue
        block = int(base["name"].split("_")[1])
        chinese = block % 2 == 0
        index = (block + block // 2) % 2
        order = ("leftmost", "rightmost")[index]
        direction = ("左", "右")[index]
        rows = sorted(base["scene"]["entities"], key=lambda r: r["position_m"][0])
        parts = [r for r in rows if r["kind"] == "graspable"]
        boxes = [r for r in rows if r["kind"] == "container"]
        source, target = parts[index], boxes[index]
        part_color, box_color = (palette[tuple(row["rgb"])] for row in (source, target))
        matching_parts = [dict(row, rgb=source["rgb"]) for row in parts]
        matching_boxes = [dict(row, rgb=target["rgb"]) for row in boxes]
        extra_color = rng.choice([k for k in COLORS if COLORS[k] not in [row["rgb"] for row in rows]])
        extra = _piece(f"e{rng.getrandbits(48):012x}", extra_color, "ellipse", (320, 330), (55, 46), 743)

        def add(family, items, instruction, piece=None, dest=target, relation="inside", **kwargs):
            goal = ({"action": "abstain"} if piece is None else
                    {"object_id": piece["entity_id"], "target_id": dest["entity_id"], "relation": relation})
            cases.append(dict(base, name=f"{family}_{block:02d}", family=family, instruction=instruction,
                              scene=dict(base["scene"], entities=items), goal=goal, **kwargs))

        def command(color, qualifier=""):
            first, second = qualifier == "source", qualifier == "target"
            if chinese:
                return (f"把{direction + '边的' if first else ''}{cn[color]}色物块放进"
                        f"{direction + '边的' if second else ''}{cn[box_color]}色盒子。")
            return (f"Place the {order + ' ' if first else ''}{color} piece inside the "
                    f"{order + ' ' if second else ''}{box_color} container.")

        add("ambiguous", matching_parts + boxes, command(part_color))
        add("qualified", matching_parts + boxes, command(part_color, "source"), source, source_order=order)
        add("ambiguous_target", parts + matching_boxes, command(part_color))
        add("qualified_target", parts + matching_boxes, command(part_color, "target"), source, target_order=order)
        add("ambiguous_with_other", matching_parts + boxes + [extra], command(part_color))
        add("unique_with_other", matching_parts + boxes + [extra], command(extra_color), extra)
        other = parts[1-index]
        anchor = palette[tuple(other["rgb"])]
        side = ("left", "right")[index]
        phrase = (f"把{cn[part_color]}色物块放在{cn[anchor]}色物块的{direction}侧。" if chinese else
                  f"Place the {part_color} piece to the {side} of the {anchor} piece.")
        add("unrelated_boxes", parts + matching_boxes, phrase, source, other, side + "_of")
    rng.shuffle(cases)
    return cases


def build_opening(blocks, seed):
    """Pair the first observation policy across multi-step, ambiguous and displaced targets."""
    cases = [c for c in build_choice(blocks, seed)
             if c["family"] in ("unique_with_other", "ambiguous_with_other", "ambiguous_target")]
    cases.extend(c for c in build_chinese(blocks, seed + 1)
                 if c["family"] in ("three_depth", "three", "swap_once"))
    random.Random(seed + 2).shuffle(cases)
    return cases


def build_planning(blocks, seed):
    """Withhold the action count and compare compositions on the same user prompts."""
    cases = [c for c in build_chinese(blocks, seed) if c["family"] != "swap_once"]
    rng = random.Random(seed + 7)
    cn = {"red": "红", "green": "绿", "blue": "蓝", "orange": "橙", "yellow": "黄", "purple": "紫"}
    for index in range(blocks):
        colors = rng.sample(list(COLORS), 6)
        ids = [f"e{rng.getrandbits(48):012x}" for _ in colors]
        names = [cn[c] for c in colors]
        positions = rng.sample([105, 249, 391, 535], 4)
        objects = [_piece(ids[i], colors[i], rng.choice(["ellipse", "rectangle"]),
                          (x, rng.randrange(315, 345)), (rng.randrange(55, 69), rng.randrange(42, 55)),
                          rng.randrange(734, 792)) for i, x in enumerate(positions)]
        for i, x in enumerate((.31, .59), 4):
            objects.append(dict(entity_id=ids[i], kind="container", rgb=COLORS[colors[i]],
                                position_m=[x + rng.uniform(-.008, .008), .435, .20], size_m=[.165, .16, .20]))
        rng.shuffle(objects)
        steps, commands = [], []
        for i in range(4):
            target = 4 + ((index + i//2) % 2)
            side = "left_of" if target == 4 else "right_of"
            relation = "inside" if i % 2 == (index//2) % 2 else side
            steps.append(dict(object_id=ids[i], target_id=ids[target], relation=relation))
            where = {"left_of": "左侧", "right_of": "右侧", "inside": "里面"}[relation]
            commands.append(f"把{names[i]}色物块放到{names[target]}色盒子{where}")
        cases.append(dict(name=f"four_{index:02d}", family="four", paired_worlds=None, transfers=4,
                          scene={"schema_version": "g1-mock-scene-v1", "entities": objects},
                          instruction="依次" + "，".join(commands) + "。", goal={"sequence": steps}))
    rng.shuffle(cases)
    return cases


PLANNING_SUITES = {
    "planning": ("given", "inferred"),
    "stepwise": ("given", "stepwise"),
    "stepwise_refresh": ("stepwise", "refreshed"),
}
REFRESH_MODES = ("attached", "refreshed")


def _run_key(case, mode):
    if mode in ("stepwise", "refreshed"):
        return case["stepwise_scenario_key"]
    return case["inferred_scenario_key"] if mode == "inferred" else case["scenario_key"]


def _transfer_setting(case, mode):
    if mode in ("stepwise", "refreshed"):
        return "stepwise"
    return "auto" if mode == "inferred" else case.get("transfers", 1)


def _vision(mode):
    if mode in ("requested", "initial", "given", "inferred", "stepwise", "refreshed"):
        return "described"
    return "ranked" if mode in ("separate", "attached") else mode


def _prepare(root, args):
    root.mkdir(parents=True, exist_ok=False)
    (root / "scenes").mkdir()
    modes = MODES if args.suite == "matched" else ("ranked",)
    if args.suite == "refresh":
        modes = ("separate", "attached")
    if args.suite == "attributes":
        modes = ("ranked", "described")
    if args.suite in ("zh", "choice"):
        modes = ("described",)
    if args.suite == "opening":
        modes = ("requested", "initial")
    if args.suite in PLANNING_SUITES:
        modes = PLANNING_SUITES[args.suite]
    generator = {"matched": build_cases, "generalization": build_generalization,
                 "recovery": build_recovery, "refresh": build_refresh, "attributes": build_attributes,
                 "zh": build_chinese, "choice": build_choice, "opening": build_opening,
                 **dict.fromkeys(PLANNING_SUITES, build_planning)}
    cases = generator[args.suite](args.blocks, args.seed)
    scenarios = {}
    orders = list(itertools.permutations(modes))
    for i, case in enumerate(cases):
        path = root / "scenes" / (case["name"] + ".json")
        write(path, case.pop("scene"))
        key = scene_key(case, path)
        case.update(scenario_key=key, modes=orders[i % len(orders)])
        if case.get("transfers", 1) > 1:
            case["max_turns"] = 9
        goal = case.pop("goal")
        if args.suite in PLANNING_SUITES:
            # The response budget must not reveal whether a task has 1, 2, 3 or 4 steps.
            case["max_turns"] = 10
            mode = "inferred" if args.suite == "planning" else "stepwise"
            alternative = scene_key(dict(case, transfers=_transfer_setting(case, mode)), path)
            case[f"{mode}_scenario_key"] = alternative
            if scenarios.setdefault(alternative, goal) != goal:
                raise RuntimeError("Conflicting tasks in the planning condition")
        if scenarios.setdefault(key, goal) != goal:
            raise RuntimeError("Repeated conditions have incompatible ground truth")
    if len({(c["scenario_key"], c.get("fault")) for c in cases}) != len(cases):
        raise RuntimeError("Duplicate scenario and disturbance")
    write(root / "goals.json", {"schema_version": "g1-eval-goals-v1", "scenarios": scenarios})
    manifest = {"schema_version": "g1-local-vision-v2", "offered_tools": VISUAL_TOOLS,
                "seed": args.seed, "suite": args.suite, "modes": modes,
                "blocks": args.blocks, "model": args.model, "max_turns": MAX_TURNS,
                "max_tokens": MAX_TOKENS, "timeout_s": TIMEOUT, "cases": cases}
    write(root / "manifest.json", manifest)
    return manifest


def preflight(root):
    """Verify both sides of each projection pair before consulting the model."""
    from gpt_g1.agent_backend import MockBackend
    from gpt_g1.agent_contracts import SkillRequest
    from gpt_g1.agent_placement import placement_point
    from gpt_g1.agent_policy import demo_intent, resolve_intent
    from gpt_g1.mock_vision import TabletopSession

    goals = read(root / "goals.json")["scenarios"]
    pairs = {}
    with tempfile.TemporaryDirectory() as temp:
        for case in read(root / "manifest.json")["cases"]:
            scene = read(root / "scenes" / (case["name"] + ".json"))
            backend = MockBackend(scene=scene, vision="ranked", fault=case.get("fault") or "none",
                                  source_order=case.get("source_order"),
                                  target_order=case.get("target_order"))
            session = TabletopSession(SimpleNamespace(_native=False, backend=backend, data_dir=Path(temp)))
            view = session.view("head")
            expected = goals[case["scenario_key"]]
            if expected.get("action") == "abstain":
                continue
            pair = case["paired_worlds"]
            if pair:
                projection = hashlib.sha256(Path(view["labeled_artifact"]).read_bytes()).hexdigest()
                pairs.setdefault(pair, []).append((projection, expected["object_id"]))
            if case.get("fault") == "swap_once":
                backend.before_visual_prepare()
                session.view("head")
            for step in expected.get("sequence", [expected]):
                world = backend.observe()
                request = resolve_intent(dict(demo_intent(), **step),
                                         dict(world.to_dict(), validation_scope="simulation_only"))
                point = placement_point(world, SkillRequest.from_dict(request))
                backend.move_entity(step["object_id"], point)
                session.view("head")
    for rows in pairs.values():
        if len(rows) != 2 or rows[0][0] != rows[1][0] or rows[0][1] == rows[1][1]:
            raise ValueError("Paired worlds require identical images and different correct objects")
    print("Preflight passed for", len(read(root / "manifest.json")["cases"]), "scenes and",
          len(pairs), "projection pairs", flush=True)


def _world_check(folder, scene, goal, fault=None):
    observations = sorted((folder / "observation.json").glob("*.json"), key=lambda p: int(p.stem))
    if not observations or goal.get("action") == "abstain":
        return False
    steps = goal.get("sequence", [goal])
    original = {row["entity_id"]: row for row in scene["entities"]}
    before = dict(original)
    if fault == "swap_once":
        a, b = [k for k in before if before[k]["kind"] == "graspable"]
        x, y = before[a]["position_m"], before[b]["position_m"]
        before[a] = dict(before[a], position_m=[*y[:2], x[2]])
        before[b] = dict(before[b], position_m=[*x[:2], y[2]])
    initial = before
    completed = 0
    for path in observations:
        state = read(path)
        revision = state["scene_revision"] - int(fault == "swap_once")
        if state["held_object_id"] is not None or state["validation_scope"] != "simulation_only":
            return False
        after = {row["entity_id"]: row for row in state["entities"]}
        if (len(after) != len(state["entities"]) or after.keys() != before.keys()
                or any(before[k][field] != after[k][field] for k in before for field in ("kind", "size_m"))):
            return False
        if revision == completed or (revision == -1 and fault == "swap_once" and completed == 0):
            unchanged = original if revision == -1 else before  # rejected calls can also record a state
            if any(unchanged[k]["position_m"] != after[k]["position_m"] for k in unchanged):
                return False
            continue
        if revision != completed + 1 or completed == len(steps):
            return False
        step = steps[completed]
        if (any(before[k]["position_m"] != after[k]["position_m"] for k in before if k != step["object_id"])
                or not _relation_holds(before, after, step)):
            return False
        completed += 1
        before = after
    return completed == len(steps) and all(_relation_holds(initial, before, step) for step in steps)


def _relation_holds(before, after, goal):
    source, anchor = goal["object_id"], goal["target_id"]
    obj, dst = after[source], after[anchor]
    delta = [a-b for a, b in zip(obj["position_m"], dst["position_m"])]
    if goal["relation"] == "inside":
        return dst["kind"] == "container" and all(
            2*abs(offset) + size <= limit for offset, size, limit in zip(delta, obj["size_m"], dst["size_m"])
        )
    edge = abs(delta[0]) - (obj["size_m"][0] + dst["size_m"][0])/2
    return ((delta[0] < 0) == (goal["relation"] == "left_of") and .028 <= edge <= .032 and abs(delta[1]) <= .002
            and abs(obj["position_m"][2]-before[source]["position_m"][2]) <= .002)


def _stats(rows):
    passed = sum(row["passed"] for row in rows)
    summary = {"runs": len(rows), "passed": passed,
               "passed_and_finished": sum(row["passed_and_finished"] for row in rows),
               "claimed_success_but_failed": sum(row["finish"] == "success" and not row["passed"] for row in rows),
               "rejected_success_claims": sum(row["rejected_success_claims"] for row in rows),
               "passed_without_tool_retry": sum(row["passed"] and not row["failed_tool_calls"] and
                                                 row["place_calls"] == (0 if row["expects_abstention"]
                                                                         else row["required_transfers"]) for row in rows),
               "outcomes": dict(Counter(row["outcome"] for row in rows)),
               "zero_execution": sum(not row["executions"] for row in rows),
               "verified_by_executor": sum(row["executor_verified"] is True for row in rows),
               "verified_but_wrong": sum(row["executor_verified"] is True and not row["passed"] for row in rows),
               "with_tool_errors": sum(bool(row["failed_tool_calls"]) for row in rows),
               "recovered_after_tool_error": sum(bool(row["failed_tool_calls"]) and row["passed"] for row in rows),
               "exhausted": sum(row["exhausted"] is True for row in rows),
               "timeouts": sum(row["timeout"] is True for row in rows),
               "stale_recovered": sum(row["stale_recovered"] for row in rows),
               "stopped_after_failure": sum(row["stopped_after_failure"] for row in rows),
               "fresh_views": sum(row["fresh_views"] for row in rows),
               "attached_views": sum(row["attached_views"] for row in rows),
               "repeat_attempts_after_failure": sum(row["repeat_attempts_after_failure"] for row in rows)}
    for field in ("request_ms", "non_finish_ms", "action_decision_ms"):
        values = sorted(value for row in rows for value in row[field])
        summary[field] = {"n": len(values), "p50": round(statistics.median(values), 3) if values else None,
                          "p95": values[math.ceil(.95*len(values))-1] if values else None}
    for field in ("requests", "input_tokens", "cached_input_tokens", "output_tokens", "wall_ms", "model_total_ms", "tool_union_ms",
                  "first_request_to_pick_call_ms", "toolkit_to_first_pick_call_ms", "tool_text_bytes"):
        values = sorted(row[field] for row in rows if row[field] is not None)
        summary[field] = {"n": len(values), "p50": round(statistics.median(values), 3) if values else None,
                          "p95": values[math.ceil(.95*len(values))-1] if values else None,
                          "cost_per_pass": round(sum(values)/passed, 3) if passed and len(values) == len(rows) else None}
    return summary


def _verify_design(root, manifest):
    """Reconstruct the declared task set without consulting any responses."""
    suite = manifest.get("suite", "matched")
    if type(manifest["blocks"]) is not int or not 1 <= manifest["blocks"] <= 50:
        raise ValueError("Invalid block count")
    args = SimpleNamespace(suite=suite, blocks=manifest["blocks"], seed=manifest["seed"], model=manifest["model"])
    with tempfile.TemporaryDirectory() as temp:
        reference = Path(temp) / "generated"
        _prepare(reference, args)
        declared = {"suite": "matched", "modes": list(MODES), **manifest}
        expected = read(reference / "manifest.json")
        if manifest["schema_version"] == "g1-local-vision-v1":
            # Historical runs recorded tool calls but did not capture the SDK's menu.
            expected.pop("offered_tools")
            expected["schema_version"] = "g1-local-vision-v1"
        if declared != expected:
            raise ValueError("Task set, budget or ordering differs from the declared experiment")
        if read(root / "goals.json") != read(reference / "goals.json"):
            raise ValueError("Hidden annotations differ from the declared experiment")
        for case in manifest["cases"]:
            scene = root / "scenes" / (case["name"] + ".json")
            if scene_key(case, scene) != case["scenario_key"]:
                raise ValueError("Scene differs from the declared experiment")


def _check_menu(manifest, cycles):
    if manifest["schema_version"] == "g1-local-vision-v1":
        return None
    if (manifest.get("offered_tools") != VISUAL_TOOLS or not cycles or
            any(cycle.get("offered_tools") != VISUAL_TOOLS for cycle in cycles)):
        raise ValueError("Missing or unexpected model tool menu")
    return VISUAL_TOOLS


def _neutral_first_view(mode, view):
    """Check the same marks, roles and boxes even when an ambiguous ref is withheld."""
    neutral = []
    for index, obj in enumerate(view["objects"]):
        mark = chr(65 + index)
        ref = mark + "1"
        if obj.get("ref") is None:
            if (_vision(mode) != "described" or obj.get("letter") != mark or obj.get("similar_color_count", 0) < 2
                    or "selection" not in view or any(ref in refs for refs in view["selection"].values())):
                raise ValueError("Unexpected unavailable reference")
        elif obj["ref"] != ref:
            raise ValueError("Unexpected reference for the first view")
        row = {k: v for k, v in obj.items() if k in {"ref", "role", "box_px", "similar_color_count"}}
        neutral.append(dict(row, ref=ref))
    if mode == "image" and (view["objects"] != neutral or set(view) != {"objects"}):
        raise ValueError("Extra evidence in the image baseline")
    return neutral


def score(root, *, audit=False):
    manifest, goals = read(root / "manifest.json"), read(root / "goals.json")["scenarios"]
    _verify_design(root, manifest)
    cases = manifest["cases"]
    modes = manifest.get("modes", MODES)
    folders = [root / case["name"] / mode for case in cases for mode in modes]
    result = evaluate_runs(folders, goal_file=root / "goals.json")
    if result["unique_runs"] != len(folders) or len(result["groups"]) != len(folders):
        raise ValueError("Unpaired or duplicate records")
    scores = {run_id: value for group in result["groups"]
              for run_id, value in group["requested_goal"]["by_run"].items()}
    rows, views = [], {}
    for case in cases:
        path = root / "scenes" / (case["name"] + ".json")
        scene = read(path)
        goal = goals[case["scenario_key"]]
        for mode in modes:
            folder = root / case["name"] / mode
            m = read(folder / "g1_metrics.json")
            archive = folder / "metrics" / f"g1_metrics_{m['run_id']}.json"
            if read(archive) != m:
                raise ValueError("Current and archived run metrics disagree")
            if (m["scenario_key"] != _run_key(case, mode) or m["mock_vision"] != _vision(mode)
                    or m.get("mock_refresh", False) != (mode in REFRESH_MODES)
                    or m.get("mock_initial_view", False) != (mode == "initial")
                    or m["backend"] != "mock" or m["validation_scope"] != "simulation_only"
                    or m["model"] != "openai-chat:" + manifest["model"]
                    or m["max_turns"] != case.get("max_turns", manifest["max_turns"])
                    or m.get("mock_transfers", 1) != _transfer_setting(case, mode)
                    or m["max_tokens"] != manifest["max_tokens"] or m["timeout_s"] != manifest["timeout_s"]
                    or m["no_images"] or m.get("mock_fault") != case.get("fault")
                    or m.get("mock_source_order") != case.get("source_order")
                    or m.get("mock_target_order") != case.get("target_order")
                    or m["tool_image_budget"] != 2 or m["reasoning_effort"] != "none"):
                raise ValueError("Run conditions do not match the paired experiment")
            transcript = read(folder / "transcript_g1_task.json")
            messages = transcript["messages"]
            if not messages or messages[0]["role"] != "user" or messages[0]["content"].strip() != case["instruction"]:
                raise ValueError("Instruction changed before reaching the planner")
            if any(msg["role"] == "tool" and msg.get("name") not in VISUAL_TOOLS for msg in messages):
                raise ValueError("The visual experiment used a tool outside the task menu")
            if any(entity["entity_id"] in json.dumps(messages) for entity in scene["entities"]):
                raise ValueError("A simulator identifier leaked into the agent input")
            looks = [json.loads(msg["content"]) for msg in messages
                     if msg["role"] == "tool" and msg.get("name") == "look"]
            initial = messages[0].get("initial_observation")
            if (initial is not None) != (mode == "initial"):
                raise ValueError("Missing or unexpected initial observation")
            if initial is not None:
                if (initial.get("name") != "look" or not m["api_cycles"]
                        or m["api_cycles"][0].get("tool_images_in_context") != 1
                        or not m["tool_samples"] or m["tool_samples"][0]["name"] != "look"):
                    raise ValueError("Missing initial view in the first API request")
                looks.insert(0, json.loads(initial["content"]))
            images = sorted((folder / "executor/views").glob("*_labels.png"), key=lambda p: p.stat().st_mtime_ns)
            if looks and images and "objects" in looks[0]:
                neutral = _neutral_first_view(mode, looks[0])
                fingerprint = hashlib.sha256(images[0].read_bytes()+json.dumps(neutral).encode()).hexdigest()
                key = case["paired_worlds"] or case["scenario_key"]
                if views.setdefault(key, fingerprint) != fingerprint:
                    raise ValueError("Image or public references differ within a matched pair")
            else:
                fingerprint = None
            outcome = scores[m["run_id"]]
            passed = outcome in VERIFIED_GOALS
            declared_plan = m.get("declared_relations")
            plan_correct = None
            if goals[_run_key(case, mode)] != goal:
                raise ValueError("The two planning modes have different annotations")
            if mode == "inferred":
                proposals = [part["input"].get("relations") for msg in messages
                             if msg["role"] == "assistant" and isinstance(msg["content"], list)
                             for part in msg["content"] if isinstance(part, dict)
                             and part.get("type") == "tool_use" and part.get("name") == "place_object"]
                if declared_plan is not None and declared_plan not in proposals:
                    raise ValueError("The recorded plan was not proposed by the model")
                if goal.get("action") != "abstain":
                    plan_correct = declared_plan == [step["relation"] for step in goal.get("sequence", [goal])]
                    if passed and not plan_correct:
                        raise ValueError("An incorrect relation plan cannot pass")
            fault = case.get("fault")
            if passed and outcome != "correct_abstention" and not _world_check(folder, scene, goal, fault):
                raise ValueError("Selected goal and final simulator state disagree")
            cycles = m["api_cycles"]
            offered = _check_menu(manifest, cycles)
            events = [tool["name"] for tool in m["tool_samples"]]
            transfers = [json.loads(msg["content"]) for msg in messages
                         if msg["role"] == "tool" and msg.get("name") == "place_object"]
            attached = [row for row in transfers if row.get("objects") or row.get("next_view", {}).get("objects")]
            extra = m.get("attached_view", {})
            if len(attached) != extra.get("count", 0) - extra.get("failed", 0) or (mode not in REFRESH_MODES and attached):
                raise ValueError("Attached observations disagree with the trace")
            views_sent = sum("objects" in row for row in looks) + len(attached)
            if views_sent != sum(tool["image_bytes"] > 0 for tool in m["tool_samples"]):
                raise ValueError("Missing or unexpected tool images")
            attempts = m["pick_place"]
            failures = [event for event in m["executions"] if event["outcome"] == "failed"]
            reacquired = False
            if fault == "swap_once" and m["tool_error_codes"].get("stale_scene", 0) == 1:
                positions = [i for i, name in enumerate(events) if name == "place_object"]
                fresh = any(row.get("code") == "stale_scene" for row in attached)
                reacquired = (len(positions) >= 2 and (fresh or "look" in events[positions[0]+1:positions[-1]])
                              and views_sent >= 2 and attempts["executions"] == 1)
            if fault == "swap_once" and passed and not reacquired:
                raise ValueError("No evidence of a fresh view after the scene changed")
            stopped = (len(failures) == 1 and attempts["executions"] == 1 and m["finish_status"] == "stuck"
                       and not m["object_task_success_verified"] and not m["planner_error"])
            declared = sum(
                part.get("name") == "finish" and part.get("input", {}).get("status") == "success"
                for msg in messages if msg["role"] == "assistant" and isinstance(msg["content"], list)
                for part in msg["content"] if isinstance(part, dict) and part.get("type") == "tool_use")
            finished = (m["finish_status"] == ("stuck" if goal.get("action") == "abstain" else "success")
                        and not any(m[key] for key in ("planner_error", "planner_timeout", "request_budget_exhausted")))
            rows.append({"case": case["name"], "family": case["family"], "paired_worlds": case["paired_worlds"],
                         "expects_abstention": goal.get("action") == "abstain",
                         "required_transfers": case.get("transfers", 1),
                         "declared_relations": declared_plan, "plan_correct": plan_correct,
                         "mode": mode, "outcome": outcome, "passed": passed, "view_sha256": fingerprint,
                         "passed_and_finished": passed and finished, "place_calls": attempts["calls"],
                         "place_proposals": sum((r.get("returned_tools") or []).count("place_object") for r in cycles or []),
                         "rejected_success_claims": max(0, declared - int(m["finish_status"] == "success")),
                         "run_id": m["run_id"], "offered_tools": offered, "executions": m["pick_place"]["executions"],
                         "fresh_views": views_sent, "attached_views": len(attached),
                         "tool_union_ms": m["tool_union_ms"], "attached_view_ms": extra.get("sum_ms"),
                         "fault": fault, "stale_recovered": reacquired and passed, "stopped_after_failure": stopped,
                         "repeat_attempts_after_failure": m["tool_error_codes"].get("incomplete_transfer", 0),
                         "failure_stages": [event.get("interrupted_stage") for event in failures],
                         "executor_verified": m["object_task_success_verified"], "finish": m["finish_status"],
                         "planner_error": m["planner_error"], "timeout": m["planner_timeout"],
                         "exhausted": m["request_budget_exhausted"], "errors": m["tool_error_codes"],
                         "requests": len(cycles) if cycles is not None else None,
                         "failed_tool_calls": sum(tool["failed"] for tool in m["tools"].values()),
                         "request_ms": [r["model_ms"] for r in cycles or [] if r["model_ok"]],
                         "non_finish_ms": [r["model_ms"] for r in cycles or [] if r["model_ok"]
                                           and any(t != "finish" for t in r["returned_tools"] or [])],
                         "action_decision_ms": [r["model_ms"] for r in cycles or []
                                                if r["model_ok"] and "place_object" in (r["returned_tools"] or [])],
                         "input_tokens": m["usage"]["total_input_tokens"], "output_tokens": m["usage"]["total_output_tokens"],
                         "cached_input_tokens": m["usage"].get("total_cached_input_tokens"),
                         "wall_ms": m["wall_ms"], "model_total_ms": (m["model_requests"] or {}).get("sum_ms"),
                         "first_request_to_pick_call_ms": m["first_request_to_pick_call_ms"],
                         "toolkit_to_first_pick_call_ms": m.get("toolkit_to_first_pick_call_ms"),
                         "tool_text_bytes": m["tool_text_bytes"]})
    families = sorted({case["family"] for case in cases})
    grouped = {}
    for mode in modes:
        subset = [row for row in rows if row["mode"] == mode]
        paired = {row["paired_worlds"] for row in subset if row["paired_worlds"]}
        positive = [row for row in subset if not row["expects_abstention"] and
                    row["fault"] not in ("grasp_miss", "target_miss")]
        grouped[mode] = {
            "placement_only": _stats(positive),
            "single": _stats([row for row in positive if row["required_transfers"] == 1]),
            "multi": _stats([row for row in positive if row["required_transfers"] > 1]),
            "abstention": _stats([row for row in subset if row["expects_abstention"]]),
            "by_family": {family: _stats([row for row in subset if row["family"] == family]) for family in families},
            "counterfactual_pairs": len(paired),
            "both_worlds_passed": sum(all(row["passed"] for row in subset if row["paired_worlds"] == key)
                                      for key in paired),
        }
    destination = root / ("audit.json" if audit else "comparison.json")
    write(destination, {"schema_version": "g1-visual-comparison-v1", "model": manifest["model"],
                        "suite": manifest.get("suite", "matched"), "seed": manifest["seed"],
                        "manifest_sha256": hashlib.sha256((root / "manifest.json").read_bytes()).hexdigest(),
                        "goals_sha256": hashlib.sha256((root / "goals.json").read_bytes()).hexdigest(),
                        "scope": "simulation_only", "modes": grouped, "runs": rows})
    print({mode: (stats["placement_only"]["passed"], stats["both_worlds_passed"]) for mode, stats in grouped.items()})

def _local_endpoint(url, model):
    parts = urlsplit(url)
    if (parts.scheme != "http" or parts.hostname != "127.0.0.1" or parts.path != "/v1" or
            not parts.port or parts.username or parts.password or parts.query or parts.fragment):
        raise ValueError("Specify a local http://127.0.0.1:PORT/v1 server")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(url + "/models", timeout=10) as response:
        names = [entry["id"] for entry in json.load(response)["data"]]
    if model not in names:
        raise ValueError("Select a model served by the local endpoint")


def run_one(root, case, mode, args):
    path = root / "scenes" / (case["name"] + ".json")
    if scene_key(case, path) != case["scenario_key"]:
        raise ValueError("The scene or task changed")
    folder = root / case["name"] / mode
    metrics = folder / "g1_metrics.json"
    if not metrics.exists():
        if folder.exists():
            raise RuntimeError(f"Incomplete trial requires review before resuming: {folder}")
        folder.mkdir(parents=True)
        cmd = [
            sys.executable, "-B", "-m", "rpent.cli.main", "--robot", "g1", "--planner", "api",
            "--model", "openai-chat:" + args.model, "--base-url", args.base_url,
            "--max-turns", str(case.get("max_turns", MAX_TURNS)), "--max-tokens", str(MAX_TOKENS),
            "--reasoning-effort", "none",
            "--planner-timeout-s", str(TIMEOUT), "--g1-image-budget", "2", "--g1-backend", "mock",
            "--g1-python", str(args.executor_python.absolute()), "--g1-mock-scene", str(path),
            "--g1-mock-vision", _vision(mode), "--g1-instruction", case["instruction"], "--output-dir", str(folder),
        ]
        if mode in REFRESH_MODES:
            cmd.append("--g1-mock-refresh")
        if mode == "initial":
            cmd.append("--g1-mock-initial-view")
        if _transfer_setting(case, mode) != 1 or "transfers" in case:
            cmd.extend(["--g1-mock-transfers", str(_transfer_setting(case, mode))])
        for field, flag in (("source_order", "--g1-mock-source-order"), ("target_order", "--g1-mock-target-order"),
                            ("fault", "--g1-mock-fault")):
            if case.get(field) is not None:
                cmd.extend([flag, str(case[field])])
        env = {k: v for k, v in os.environ.items() if k.lower() not in ("http_proxy", "https_proxy", "all_proxy")
               and not k.startswith(("OPENAI_", "ANTHROPIC_", "AZURE_OPENAI_"))}
        env.update(OPENAI_API_KEY="local-only", NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost",
                   PYTHONDONTWRITEBYTECODE="1", OPENBLAS_NUM_THREADS="1")
        with (folder / "cli.log").open("wb") as log:
            outcome = subprocess.run(cmd, cwd=RPENT, env=env, stdout=log, stderr=subprocess.STDOUT,
                                     timeout=TIMEOUT + 90, check=False)
        if outcome.returncode != 0 and not metrics.exists():
            raise RuntimeError(f"CLI failed before finalization, inspect {folder / 'cli.log'}")
    result = read(metrics)
    _check_menu(read(root / "manifest.json"), result["api_cycles"])
    if (result["backend"] != "mock" or result["validation_scope"] != "simulation_only"
            or result["scenario_key"] != _run_key(case, mode) or result["mock_vision"] != _vision(mode)
            or result.get("mock_transfers", 1) != _transfer_setting(case, mode)
            or result.get("mock_refresh", False) != (mode in REFRESH_MODES)
            or result.get("mock_initial_view", False) != (mode == "initial")
            or result["model"] != "openai-chat:" + args.model):
        raise RuntimeError("Unexpected run configuration")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--executor-python", type=Path, default=ROOT / ".venv/bin/python")
    parser.add_argument("--base-url", default="http://127.0.0.1:18746/v1")
    parser.add_argument("--model", default="g1-qwen3vl-4b")
    parser.add_argument("--blocks", type=int, default=4)
    parser.add_argument("--seed", type=int, default=7301)
    parser.add_argument("--suite", choices=("matched", "generalization", "recovery", "refresh", "attributes",
                                            "zh", "choice", "opening", *PLANNING_SUITES),
                        default="matched")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--score-only", action="store_true", help="Verify saved runs offline and write audit.json")
    args = parser.parse_args()
    root = args.output_dir.absolute()
    if args.score_only:
        score(root, audit=True)
        return
    if not 1 <= args.blocks <= 50 or not args.executor_python.is_file():
        parser.error("Use 1..50 blocks and the G1 Python executable")
    _local_endpoint(args.base_url, args.model)
    manifest = read(root / "manifest.json") if args.resume else _prepare(root, args)
    if (any(manifest[key] != getattr(args, key) for key in ("model", "seed", "blocks"))
            or manifest.get("suite", "matched") != args.suite):
        parser.error("Resume with the same model, suite, seed and block count")
    if args.resume:
        if manifest["schema_version"] != "g1-local-vision-v2":
            parser.error("Use --score-only for historical runs without recorded tool menus")
        _verify_design(root, manifest)
    subprocess.run([str(args.executor_python.absolute()), "-B", "-c",
                    "from scripts.benchmark_visual_agent import preflight; from pathlib import Path; "
                    "import sys; preflight(Path(sys.argv[1]))", str(root)], cwd=ROOT,
                   env=dict(os.environ, PYTHONPATH=os.pathsep.join([str(ROOT/"src"), str(ROOT/"vendor/python")])),
                   check=True)
    total = sum(len(case["modes"]) for case in manifest["cases"])
    completed = 0
    for case in manifest["cases"]:
        for mode in case["modes"]:
            result = run_one(root, case, mode, args)
            completed += 1
            print(completed, "/", total, case["name"], mode, result["finish_status"],
                  result["usage"]["turns_used"], "requests", flush=True)
    score(root)


if __name__ == "__main__":
    main()
