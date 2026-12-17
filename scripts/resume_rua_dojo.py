"""Preserve and join a local, officially resumed single-environment run.

This script cannot launch a simulator or modify its checkpoints. Before
each restart save its current prefix. Reuse the identical ROBODOJO_RUN_ID
with a new, empty policy directory. Once the official evaluator is done,
make a separate view of these directories. Unfinished attempts are retained
in the timeline but cannot supply an extra result for a layout.
"""

import argparse
import json
from pathlib import Path
import re

from rua_dojo.protocol import read, digest
from rua_dojo.records import capture, slots
from verify_rua_dojo import check_result, check_resume


def dump(path, obj):
    with path.open("x") as out:
        json.dump(obj, out, indent=2, ensure_ascii=False, allow_nan=False)
        out.write("\n")


def snapshot(root, bench, original, attempt):
    spec = read(root / (original + "-protocol.json"))
    p = spec["protocol"]
    run = (root / original / "run_id").read_text().strip()
    deployment = p.get("adapter", "AgentRUA")
    assert re.fullmatch(r"[A-Za-z0-9_-]+", run)
    assert deployment in (
        "AgentRUA",
        "AgentFeedback",
        "AgentGlide",
        "AgentSpan",
        "AgentSteer",
        "AgentSight",
        "AgentTap",
        "AgentPulse",
    ) and re.fullmatch(r"\w+", p["task"])
    assert p["seed"] in (0, 1, 2) and p["profile"] in ("27b", "4b", "fast")
    parent = (
        bench
        / "eval_result/RoboDojo"
        / p["task"]
        / deployment
        / "arx_x5"
        / f"{p['seed']}_{p['profile']}"
    )
    official = read(parent / run / "_result.json")
    before = read(parent / ("_resume_" + run + ".json"))
    k = len(check_result(official))
    assert 0 < k < len(p["layouts"]) and not (root / attempt).exists()
    assert before["run_id"] == run and before["task_name"] == p["task"]
    assert before["policy_name"] == deployment and before["eval_seed"] == p["seed"]
    assert (
        before["additional_info"] == p["profile"]
        and before["details"] == official["details"]
    )
    assert before["completed_layout_ids"] == list(range(k))
    assert not before["abandoned_layout_ids"] and not before["unstable_layout_ids"]
    dump(
        root / (attempt + "-before.json"),
        dict(before=before, official=official, registered=spec),
    )
    print("Next layout", k, "run", run)


def join(root, bench, parts, output):
    first = parts[0]
    spec = read(root / (first + "-protocol.json"))
    p = spec["protocol"]
    run = (root / first / "run_id").read_text().strip()
    adapter = p.get("adapter", "AgentRUA")
    assert re.fullmatch(r"[A-Za-z0-9_-]+", run)
    assert adapter in (
        "AgentRUA",
        "AgentFeedback",
        "AgentGlide",
        "AgentSpan",
        "AgentSteer",
        "AgentSight",
        "AgentTap",
        "AgentPulse",
    ) and re.fullmatch(r"\w+", p["task"])
    assert p["seed"] in (0, 1, 2) and p["profile"] in ("27b", "4b", "fast")
    parent = (
        bench
        / "eval_result/RoboDojo"
        / p["task"]
        / adapter
        / "arx_x5"
        / f"{p['seed']}_{p['profile']}"
    )
    final = read(parent / run / "_result.json")
    assert len(check_result(final)) == len(p["layouts"])
    assert not (parent / ("_resume_" + run + ".json")).exists()
    assert read(root / parts[-1] / "protocol.json") == spec
    sources = []
    resumes = []
    for i, tag in enumerate(parts):
        d = root / tag
        assert (d / "run_id").read_text().strip() == run
        assert read(d / "bound.json")["profile"] == p["profile"]
        files = slots(d)
        if i + 1 < len(parts):
            record = read(root / (parts[i + 1] + "-before.json"))
            assert record["registered"] == spec
            n = len(check_result(record["official"]))
            count = n - len(sources)
            assert count >= 0 and count <= len(files) <= count + 1
            unfinished = capture(files[-1]) if count < len(files) else []
            assert isinstance(unfinished, list)
            resumes.append(
                dict(
                    before=record["before"],
                    official=record["official"],
                    source=tag,
                    count=count,
                    prefix=[digest(capture(f)) for f in files[:count]],
                    interrupted=unfinished,
                )
            )
            files = files[:count]
        sources.extend(files)
    extra = {
        tag: read(root / (tag + "-runtime.json"))
        for tag in parts
        if (root / (tag + "-runtime.json")).is_file()
    }
    evidence = dict(run=run, parts=parts, checkpoints=resumes, runtime=extra)
    for tag, amended in extra.items():
        if "tensor_placement" in amended["protocol"]:
            assert (
                read(root / (tag + "-placement.json"))
                == amended["protocol"]["tensor_placement"]
            )
    check_resume(evidence, p, final, [capture(f) for f in sources])
    out = root / output
    out.mkdir()
    for i, f in enumerate(sources):
        (out / f"{i:03d}").symlink_to(f.parent.resolve(), target_is_directory=True)
    for f in ("run_id", "bound.json", "protocol.json"):
        (out / f).symlink_to((root / parts[-1] / f).resolve())
    dump(out / "continuation.json", evidence)
    print("Joined", len(sources), "layouts using", len(parts), "policy sessions")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, required=True)
    ap.add_argument("--bench", type=Path, required=True)
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--snapshot", nargs=2, metavar=("ORIGINAL", "NEXT"))
    group.add_argument("--join", nargs="+", metavar="PART")
    ap.add_argument("--out")
    a = ap.parse_args()
    parts = a.snapshot or a.join
    if (
        len(set(parts)) != len(parts)
        or len(parts) < 2
        or not all(re.fullmatch("[a-z0-9-]+", p) for p in parts)
    ):
        ap.error("Use distinct relative run names")
    if a.snapshot:
        snapshot(a.root, a.bench, *a.snapshot)
    else:
        if not a.out or not re.fullmatch("[a-z0-9-]+", a.out):
            ap.error("Select a new joined run name")
        join(a.root, a.bench, parts, a.out)


if __name__ == "__main__":
    main()
