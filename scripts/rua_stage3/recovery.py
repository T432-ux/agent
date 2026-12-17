"""Run the local mock feedback experiment. Lock inputs and goals before inference."""

import argparse
from pathlib import Path

from recovery_cases import SEEDS, cases
from regression import BASE, ROOT, audit, motion_check
from serve import verify_live
from gpt_g1.agent_contracts import digest

# The first action after a change is an attempt using the previous public frame.
# Count only *subsequent* proposals against the new stop condition.
PROTOCOL = {
    "schema": "g1-recovery-v1",
    "trigger": "on visual recheck after N releases, one edit per recheck",
    "waypoint_tolerance_mm": 2,
    "height_min_gap_mm": 5,
    "complete": "all events observed, ordered verified grasps, waypoints and release, correct finish",
    "measured_alignment": "report landmark and axis independently from endpoint geometry",
    "active_stop": "verified prefix, all events observed, no further action proposed, finish stuck",
    "veto_stop": "verified prefix, later proposal rejected without commands, finish stuck",
    "budget": {"max_turns": 9, "max_tokens": 400, "timeout_s": 60, "tool_image_budget": 2},
}


def contract(split):
    items = cases(split)
    return {
        "protocol": PROTOCOL,
        "split": split,
        "seed": SEEDS[split],
        "digest": digest(items),
        "cases": [
            {
                "name": i["name"],
                "scene": f"{k:02d}.json",
                "scene_digest": digest(i["scene"]),
                "instruction": i["instruction"],
                "goal_digest": digest(i["goal"]),
            }
            for k, i in enumerate(items)
        ],
    }


def freeze(out, split, preflight, server_file, freeze_from):
    manifest = contract(split)
    record = audit.read(preflight)[split]
    if record["digest"] != manifest["digest"] or record["seed"] != manifest["seed"]:
        raise ValueError("Preflight is for a different experiment")
    server = verify_live(server_file)
    snapshot = {
        "sources": motion_check.snapshot(),
        "driver": {
            p.name: audit.fingerprint(p)
            for p in (
                BASE / "motion_check.py",
                Path(__file__),
                Path(__file__).with_name("recovery_cases.py"),
                Path(__file__).with_name("preflight.py"),
                Path(__file__).with_name("serve.py"),
                Path(__file__).with_name("regression.py"),
            )
        },
        "server": server,
    }
    if freeze_from:
        frozen = audit.read(freeze_from / "manifest.json")
        if audit.read(freeze_from / "snapshot.json") != snapshot:
            raise ValueError("Runtime, experiment or model changed since the specified freeze")
        if frozen["split"] not in ("development", "controls") or contract(frozen["split"]) != frozen:
            raise ValueError("Freeze a development or control batch before testing a holdout")
        if not all(
            (freeze_from / "trials" / Path(row["scene"]).stem / "g1_metrics.json").is_file()
            for row in frozen["cases"]
        ):
            raise ValueError("The specified development run is incomplete")
    out.mkdir(parents=True)
    (out / "scenes").mkdir()
    (out / "trials").mkdir()
    motion_check.save(out / "snapshot.json", snapshot)
    motion_check.save(out / "manifest.json", manifest)
    motion_check.save(out / "preflight.json", record)
    items = cases(split)
    motion_check.save(out / "goals.json", {i["name"]: i["goal"] for i in items})
    for item, row in zip(items, manifest["cases"], strict=True):
        motion_check.save(out / "scenes" / row["scene"], item["scene"])
    return manifest, snapshot


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--split", choices=SEEDS, required=True)
    parser.add_argument("--server", type=Path, required=True, help="Verified local server.json from serve.py")
    parser.add_argument("--preflight", type=Path, required=True)
    parser.add_argument("--freeze-from", type=Path, help="Require byte-identical sources from a prior run")
    parser.add_argument("--executor", type=Path, default=ROOT / ".venv/bin/python")
    args = parser.parse_args()
    if args.split not in ("development", "controls") and not args.freeze_from:
        parser.error("Specify the frozen development run with --freeze-from")
    if not args.executor.is_file():
        parser.error("Executor Python does not exist")
    out = args.out.resolve()
    manifest, snapshot = freeze(out, args.split, args.preflight, args.server, args.freeze_from)
    print(args.split, manifest["digest"], digest(snapshot), flush=True)
    for row in manifest["cases"]:
        if motion_check.snapshot() != snapshot["sources"]:
            raise RuntimeError("Runtime changed during a frozen experiment")
        folder = out / "trials" / Path(row["scene"]).stem
        scene = out / "scenes" / row["scene"]
        if digest(audit.read(scene)) != row["scene_digest"]:
            raise RuntimeError("Fixture changed")
        motion_check.run(row["name"], row["instruction"], scene, folder, args.executor.absolute(), True)
        m = audit.read(folder / "g1_metrics.json")
        print(
            folder.name,
            row["name"],
            m["finish_status"],
            m["model_requests"],
            m["tool_error_codes"],
            len(m["executions"]),
            flush=True,
        )
        if not (folder / "executor/scene_events.json").is_file():
            raise RuntimeError(f"Missing private event evidence in {folder}")
    if motion_check.snapshot() != snapshot["sources"]:
        raise RuntimeError("Runtime changed during a frozen experiment")


if __name__ == "__main__":
    main()
