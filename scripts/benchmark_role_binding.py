"""Compare fixed example IDs with role binding on identical synthetic pick/place scenes."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import random
import tempfile

from gpt_g1.agent_backend import MockBackend
from gpt_g1.agent_cli import run_demo
from gpt_g1.agent_contracts import AgentError
from gpt_g1.agent_memory import write_json
from gpt_g1.agent_policy import bread_demo_intent, demo_intent
from gpt_g1.agent_runtime import AgentRuntime


def scenes(rng):
    def new_id():
        return f"e_{rng.getrandbits(48):012x}"

    def fixture(*entities):
        rows = list(entities)
        rng.shuffle(rows)
        return {"schema_version": "g1-mock-scene-v1", "entities": rows}

    item = {"entity_id": new_id(), "kind": "graspable",
            "position_m": [rng.uniform(.32, .55), rng.uniform(.08, .19), rng.uniform(.11, .18)],
            "size_m": [rng.uniform(.02, .09), rng.uniform(.02, .08), rng.uniform(.02, .06)]}
    tray = {"entity_id": new_id(), "kind": "container",
            "position_m": [rng.uniform(.32, .55), rng.uniform(.36, .46), rng.uniform(.10, .16)],
            "size_m": [rng.uniform(.14, .20), rng.uniform(.13, .18), rng.uniform(.09, .15)]}
    first = dict(item, entity_id="bread")
    second = dict(tray, entity_id="green_box")
    choice = fixture(item, tray, dict(item, entity_id=new_id(), position_m=[.23, .26, .13]))
    yield "original_ids", fixture(first, second), {}, ("bread", "green_box")
    yield "renamed", fixture(item, tray), {}, (item["entity_id"], tray["entity_id"])
    yield "two_objects", choice, {}, None
    yield "selected_object", choice, {"object_id": item["entity_id"]}, (item["entity_id"], tray["entity_id"])
    yield "two_targets", fixture(item, tray, dict(tray, entity_id=new_id(), position_m=[.65, .21, .14])), {}, None
    yield "missing_target", fixture(item), {}, None
    yield "oversized", fixture(dict(first, size_m=[.28, .04, .05]), second), {}, None


def trial(scene, intent, expected):
    with tempfile.TemporaryDirectory() as directory:
        backend = MockBackend(scene=scene)
        before = {entity.entity_id: entity.position_m for entity in backend.observe().entities}
        with AgentRuntime(Path(directory), backend) as runtime:
            try:
                result = run_demo(runtime, intent)
            except AgentError as exc:
                if exc.code not in {"ambiguous_intent", "invalid_target"} or backend.commands:
                    raise
                return "rejected_" + exc.code
            if expected is None or (result["object_id"], result["target_id"]) != expected:
                raise RuntimeError("Unexpected binding or action in an unresolved scene")
            item, tray = expected
            after = {entity.entity_id: entity.position_m for entity in backend.observe().entities}
            if not result["task_verified"] or after != {**before, item: before[tray]}:
                raise RuntimeError("Mock outcome or untouched entity positions were incorrect")
            return "verified"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--trials", type=int, default=20)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not 1 <= args.trials <= 1000:
        parser.error("Use 1..1000 trials per condition")
    rng = random.Random(args.seed)
    results = {}
    for _ in range(args.trials):
        for name, scene, selection, expected in scenes(rng):
            counts = results.setdefault(name, {"fixed_ids": Counter(), "roles": Counter()})
            counts["fixed_ids"][trial(scene, bread_demo_intent(), expected)] += 1
            actual = trial(scene, dict(demo_intent(), **selection), expected)
            if (actual == "verified") != (expected is not None):
                raise RuntimeError(f"Unexpected result for {name}: {actual}")
            counts["roles"][actual] += 1
    report = {"scope": "simulation_only", "seed": args.seed, "trials_per_case": args.trials,
              "hardware_commands": 0, "model_requests": 0, "cases": results}
    if args.output:
        write_json(args.output, report)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
