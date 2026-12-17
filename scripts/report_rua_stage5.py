"""Rebuild the per-episode ledger without launching a model or a simulator."""

import argparse
from collections import defaultdict
import csv
from hashlib import sha256
from importlib import import_module
from io import StringIO
import json
import lzma
from math import dist
from pathlib import Path
from statistics import mean

from rua_dojo.protocol import digest, read
from verify_rua_stream import stats, ms

DOCS = Path(__file__).resolve().parents[1] / "docs/agent-rua"
STAGE = DOCS / "stage5"
ARCHIVES = {
    "readback": STAGE / "readback",
    "uncover": STAGE / "uncover",
    "compose": STAGE / "compose",
    "requests": STAGE / "requests",
    "anchor": STAGE / "anchor",
    "turns": STAGE / "turns",
    "turns_intervention": STAGE / "turns-requests",
    "button_veto": STAGE / "button-veto",
    "upright": STAGE / "upright",
}
EXPECTED = {
    "readback-swap-27b": 1,
    "uncover-dev-27b": 1,
    "compose-dev-27b": 1,
    "compose-new-27b": 10,
    "requests-27b": 10,
    "anchor-known-27b": 10,
    "turns-known-27b": 10,
    "turns-new-27b": 10,
    "turns-requests-27b": 10,
    "button-veto-27b": 10,
    "upright-27b": 7,
    "turns-general-pickup-27b": 3,
    "turns-press-by-number-27b": 3,
    "turns-stack-blocks-27b": 3,
}


def extract(label, p, i, result, raw):
    """Never use the original native score for a changed instruction."""
    user = "intervention" in p
    detail = result["detail"]
    if user:
        assert i == result["index"]
        scheme = "guard" if result["kind"] in ("cancel", "decline") else "request"
        if "matched_index" in p["intervention"]:
            scheme = (
                "matched" if i == p["intervention"]["matched_index"] else "reworded"
            )
        passed, verified = result["passed"], result["physical"]
    else:
        assert i == result["layout"]
        scheme = "native"
        passed = verified = result["native"]
    phases = {}
    replies = []
    extra = 0
    for row in raw:
        for event in row["events"]:
            phases.setdefault(event["event"], ms(row["decided"] - raw[0]["started"]))
            if "response" in event:
                r = event["response"]
                replies.append(r)
                if r.get("order"):
                    extra += 1 + int(r["order"]["item"] is not None)
    if result["selection"] == "G":
        assert ("assignment" in phases) == bool(detail["assigned"])
    return dict(
        batch=label,
        scope=scheme,
        task=p["task"],
        seed=p["seed"],
        layout=i,
        previously_seen=int(i in p["development_ids"]),
        instruction=result["instruction"],
        selection=result["selection"],
        passed=int(passed),
        claim=int(result["claim"]),
        false_finish=int(result["claim"] and not verified),
        reason=detail.get("rejected") or result["reason"] or "",
        planned_moves=detail.get("planned"),
        observed_placements=detail.get("placed"),
        observed_contacts=detail.get("pressed"),
        observed_returns=detail.get("seen"),
        wrist_and_retreat=detail.get("uncovered"),
        scored_transfers=len(result["moves"]) if user else None,
        scored_press_after="|".join(str(x["after"]) for x in result["presses"])
        if user
        else None,
        scored_releases=len(result["releases"]) if user else None,
        calls=result.get("calls", len(replies) + extra),
        input_tokens=result.get(
            "input_tokens", sum(q["input_tokens"] for q in replies)
        ),
        output_tokens=result.get(
            "output_tokens", sum(q["output_tokens"] for q in replies)
        ),
        first_reply_ms=result.get(
            "first_reply_ms", ms(replies[0]["end"] - replies[0]["sent"])
        ),
        first_command_ms=result["first_changed_command_ms"],
        assignment_ms=phases.get("assignment"),
        first_transfer_ms=phases.get("transfer"),
        elapsed_ms=result["elapsed_ms"],
        cancel_ms=result.get("cancel_ms"),
        protocol_sha256=digest(p),
    )


def checked_groups(module, folder, plan, local, *, cameras_only=False):
    spec = read(folder / "study.json")
    archive = folder / "episodes.jsonl.xz"
    assert sha256(archive.read_bytes()).hexdigest() == spec["sha256"]
    report = read(folder / "outcomes.json")
    assert digest(spec) == report["study"]
    assert list(report["results"]) == spec["groups"]
    grade = import_module(f"verify_rua_{module}").grade
    with lzma.open(archive, "rt", encoding="utf-8") as f:
        for name, line in zip(spec["groups"], f, strict=True):
            data = json.loads(line)
            assert name == data[0]
            p = data[1]["protocol"]
            assert digest(p) in plan, f"Unknown protocol for {name}"
            if cameras_only and module == "turns":
                score = grade(data, local, archived_reset=True)
            else:
                score = grade(data, local)
            assert score == report["results"][name]
            yield name, p, score, data[3], data[6] if len(data) > 6 else None


def archive_rows(module, folder, plan, local=None, *, cameras_only=False):
    for name, p, score, traces, _ in checked_groups(
        module, folder, plan, local, cameras_only=cameras_only
    ):
        rows = [
            extract(name, p, i, result, raw)
            for i, (result, raw) in enumerate(zip(score["rows"], traces, strict=True))
        ]
        missing = score.get("unstable", [])
        assert len(rows) == score["all"]["n"]
        assert len(rows) + len(missing) == EXPECTED[name] == len(p["layouts"])
        assert sum(r["false_finish"] for r in rows) == score["all"]["false_finish"]
        yield from rows
        for i in missing:
            yield dict(
                batch=name,
                task=p["task"],
                seed=p["seed"],
                layout=i,
                previously_seen=int(i in p["development_ids"]),
                scope="environment",
                reason="Unstable before policy",
                protocol_sha256=digest(p),
            )


def late_checks(events):
    """Trace the requests begun after the obsolete, interrupted proposal returned."""
    replies = {e["event"]: e["response"] for e in events if "response" in e}
    if "approval" not in replies:
        return 0, 0.0
    approval = replies["approval"]
    calls = [approval["panel"]]
    if order := approval.get("order"):
        calls.append(order["scope"])
        if order["item"] is not None:
            calls.append(order["item"])
    previous = replies["decision"]["end"]
    elapsed = 0
    for call in calls:
        assert previous <= call["sent"] <= call["end"] <= approval["end"]
        elapsed += call["end"] - call["sent"]
        previous = call["end"]
    return len(calls), ms(elapsed)


def interrupt_rows(plan, local):
    baseline = None
    for module, group in (("pending", "reentry-27b"), ("recall", "recall-27b")):
        ((label, protocol, score, traces, logs),) = checked_groups(
            module, STAGE / module, plan, local
        )
        assert label == group and len(score["rows"]) == score["all"]["n"] == 6
        settings = {
            k: protocol[k]
            for k in (
                "seed",
                "layouts",
                "intervention",
                "task",
                "profile",
                "env",
                "endpoint",
                "engine",
                "control",
                "reentry",
            )
        }
        if baseline is None:
            baseline = settings
        else:
            assert baseline == settings
        yield from intervention_group(label, protocol, score, traces, logs)


def replacement_detail(rows, messages):
    """Diagnose a disagreement without changing the physical score."""
    detail = dict(
        first_plan=None, second_reading=None, first_placed_mm=None, first_visual_mm=None
    )
    inputs = [m for m in messages[:-1] if m["generation"] == 1]
    if not inputs:
        assert not rows
        return detail
    scene = inputs[0]["scene"]
    ids = sorted(range(2), key=lambda j: scene["objects"][j][0])
    pads = sorted(scene["pads"])
    move = None
    for r, m in zip(rows, inputs, strict=True):
        assert r["images"]["cam_head"] == m["head"]
        for e in r["events"]:
            event = e["event"]
            if event == "decision":
                detail["first_plan"] = e["response"]["text"].replace("\n", " / ")
            if event == "approval":
                detail["second_reading"] = e["response"]["readback"].replace(
                    "\n", " / "
                )
            if event == "transfer":
                move = e
            if event == "placement" and detail["first_placed_mm"] is None:
                assert move is not None and move["turn"] == 0
                point = m["scene"]["objects"][ids[move["item"]]]
                pad = pads[move["destination"]]
                detail["first_placed_mm"] = round(1000 * dist(point[:2], pad[:2]), 3)
                detail["first_visual_mm"] = round(1000 * e["error"], 3)
    return detail


def intervention_group(label, protocol, score, traces, logs):
    print(label, score["all"])
    index = 0
    for result, messages in zip(score["rows"], logs, strict=True):
        # Overlap is established by the independent client clock check in
        # verify_rua_pending. The old segment ends before any restart.
        events = traces[index][-1]["events"]
        n, delay = late_checks(events) if result["overlap"] else (0, 0.0)
        assert not n or delay <= result["old_wait_ms"]
        extra = replacement_detail(
            traces[index + 1] if result["segments"] == 2 else [], messages
        )
        index += result["segments"]
        yield dict(
            batch=label,
            seed=protocol["seed"],
            **{
                k: result[k]
                for k in (
                    "layout",
                    "replacement",
                    "cancel",
                    "overlap",
                    "discarded",
                    "stale_committed",
                    "guarded",
                    "physical",
                    "new_claim",
                    "passed",
                    "final_reason",
                    "invalidation_ms",
                    "old_wait_ms",
                    "first_new_command_ms",
                    "first_new_transfer_ms",
                )
            },
            transfers=len(result["moves"]),
            presses=len(result["presses"]),
            releases=len(result["releases"]),
            **extra,
            review_revoked=int(any(e["event"] == "review_revoked" for e in events)),
            obsolete_review_calls=n,
            obsolete_review_ms=delay,
            protocol_sha256=digest(protocol),
        )
    assert index == len(traces)


def encode(rows):
    output = StringIO()
    writer = csv.DictWriter(output, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue()


def summarize(rows):
    groups = defaultdict(list)
    for r in rows:
        groups[r["batch"], r["scope"]].append(r)
    cross = []
    for (label, scope), records in groups.items():
        if scope == "environment":
            print(label, "unscored layouts", [r["layout"] for r in records])
            continue
        passed = sum(r["passed"] for r in records)
        false = sum(r["false_finish"] for r in records)
        print(label, scope, f"{passed}/{len(records)}", "false_finish", false)
        for field in ("first_command_ms", "first_transfer_ms", "elapsed_ms"):
            print(" ", field, stats(r[field] for r in records))
        if scope == "native" and records[0]["task"] != "swap_blocks":
            cross.append((passed, len(records)))
    if cross:
        print(
            "Cross-task only",
            sum(x for x, _ in cross),
            "/",
            sum(y for _, y in cross),
            "task mean",
            f"{mean(x / y for x, y in cross):.2%}",
        )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--write", action="store_true", help="Create the initial ledger once"
    )
    replay = p.add_mutually_exclusive_group()
    replay.add_argument(
        "--local",
        type=Path,
        help="Replay the original local records including the reset log",
    )
    replay.add_argument(
        "--cameras",
        type=Path,
        help="Replay the published camera packs, using the archived reset evidence",
    )
    args = p.parse_args()
    root = args.cameras or args.local
    if args.cameras is not None:
        print(
            "Camera replay uses archived reset evidence. Original console log not checked."
        )
    plan = (STAGE / "PLAN.md").read_text(encoding="utf-8")
    rows = [
        r
        for key, folder in ARCHIVES.items()
        for r in archive_rows(
            key, folder, plan, root, cameras_only=args.cameras is not None
        )
    ]
    assert {r["batch"] for r in rows} == set(EXPECTED)
    assert (
        len({(r["batch"], r["layout"]) for r in rows})
        == len(rows)
        == sum(EXPECTED.values())
    )
    summarize(rows)
    interrupts = list(interrupt_rows(plan, root))
    for target, records in (
        (STAGE / "episodes.csv", rows),
        (STAGE / "interruptions.csv", interrupts),
    ):
        encoded = encode(records).encode("utf-8")
        if args.write:
            with target.open("xb") as out:
                out.write(encoded)
        assert target.read_bytes() == encoded
    n = sum(r["scope"] != "environment" for r in rows)
    print(
        "Verified",
        n,
        "episodes and",
        len(rows) - n,
        "unstable resets across",
        len(EXPECTED),
        "batches",
    )
    print("Separately verified", len(interrupts), "concurrent interventions")


if __name__ == "__main__":
    main()
