"""Check matched physical histories, first discrepancies, and claimed completions."""

import argparse
from hashlib import sha256
import json
import lzma
from pathlib import Path
import sys

import numpy as np

SCRIPTS = Path(__file__).resolve().parent
sys.path[:0] = [str(SCRIPTS / p) for p in ("rua_stream", "rua_transfer", "../src")]

from rua_relative.cases import generate  # noqa: E402
from rua_relative.episode import TAIL  # noqa: E402
from rua_relative.pairs import summarize, validate  # noqa: E402
from rua_relative.protocol import HERE, check, digest, manifest, read  # noqa: E402
from rua_runs import store  # noqa: E402


def matched(case, pair):
    """Compare only values preceding *either* external event."""
    details = validate(case, pair)
    left, right = pair["project"], pair["live"]
    at = [r["private"]["at"] for r in (left, right)]
    s, t = left["score"], right["score"]
    item = dict(
        index=case.index,
        kind=case.kind,
        same_inputs=details["inputs"],
        same_timing=details["signals"],
        same_prefix=details["prefix"],
        project=s["passed"],
        live=t["passed"],
        touch=all("touch" in a for a in at),
    )
    cut = min([i for a in at for i in a.values()], default=None)
    if cut is not None:
        commands = [np.array(r["public"]["commands"])[:cut] for r in (left, right)]
        bodies = [np.array(r["private"]["poses"])[: cut + 1] for r in (left, right)]
        if len(commands[0]) != len(commands[1]) or len(bodies[0]) != len(bodies[1]):
            item["unequal_duration"] = True
        else:
            diff = np.abs(commands[0] - commands[1])
            xyz = np.linalg.norm(bodies[0][:, :, :3] - bodies[1][:, :, :3], axis=2)
            item.update(
                cutoff=cut,
                first_difference=next((i for i, d in enumerate(diff) if d.any()), None),
                max_command_xyz_mm=round(
                    float(np.linalg.norm(diff[:, :3], axis=1).max()) * 1000, 6
                ),
                max_body_xyz_mm=round(float(xyz.max()) * 1000, 6),
            )
    if not t["passed"]:
        data = right["public"]
        poses = np.array(right["private"]["poses"])
        a = case.first[0]
        anchor = poses[-TAIL:, a, :3]

        def mm(x):
            return round(float(x) * 1000, 4)

        movement = np.linalg.norm(anchor[:, :2] - anchor[0, :2], axis=1).max()
        delta = np.max(np.abs(anchor[:, 2] - poses[0, a, 2]))
        item["failure"] = dict(
            reason=data["reason"] or data["state"],
            start_ok=t["plan"],
            revision_ok=t["revision"],
            first=t["first"],
            second=t["second_lift"],
            claimed=t["claimed"],
            incorrect=t["wrong"],
            last_window_movement_mm=mm(movement),
            last_window_height_mm=mm(delta),
            relative_error_mm=t["terminal"],
            after_touch_stable=bool(movement <= 0.002 and delta < 0.003)
            if "touch" in at[1]
            else None,
        )
    return item


def contrast(seq):
    return dict(
        n=len(seq),
        project=sum(r["project"] for r in seq),
        live=sum(r["live"] for r in seq),
        gain=[r["index"] for r in seq if r["live"] and not r["project"]],
        loss=[r["index"] for r in seq if r["project"] and not r["live"]],
    )


def audit(report, split, model):
    reg = read(report / "protocol.json")
    check(reg)
    stem = f"{split}-{model}"
    summary = read(report / (stem + ".json"))
    compressed = report / (stem + ".jsonl.xz")
    if (
        digest(manifest(reg, model, split)) != summary["manifest"]
        or sha256(compressed.read_bytes()).hexdigest() != summary["sha256"]
    ):
        raise ValueError("Unexpected registration or archive")
    with lzma.open(compressed) as fp:
        pairs = [json.loads(row) for row in fp]
    cases = generate(split)
    if summarize(cases, pairs) != summary["scores"]:
        raise ValueError("Mismatch while grading trajectories")
    rows = [matched(c, r) for c, r in zip(cases, pairs, strict=True)]
    assigned = [r for r in rows if r["kind"] in ("after", "carry", "both")]
    exact = [
        r
        for r in assigned
        if r["same_inputs"] and r["same_timing"] and r["same_prefix"] and r["touch"]
    ]
    neither = [r for r in rows if r["kind"] in ("static", "edit")]
    return dict(
        study=digest(summary),
        model=model,
        split=split,
        scheduled_slide=contrast(assigned),
        exact_slide=contrast(exact),
        no_slide_placement=contrast(neither),
        rows=rows,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, default=HERE)
    parser.add_argument("--model", choices=("4b", "27b"), required=True)
    parser.add_argument("--split", choices=("test", "transfer"), required=True)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    result = audit(args.report, args.split, args.model)
    target = args.report / f"matched-{args.split}-{args.model}.json"
    if args.write:
        store(target, result)
    if read(target) != result:
        raise ValueError("Unexpected comparison")
    for group in ("scheduled_slide", "exact_slide", "no_slide_placement"):
        x = result[group]
        print(group, x["n"], x["project"], x["live"], len(x["gain"]), len(x["loss"]))
