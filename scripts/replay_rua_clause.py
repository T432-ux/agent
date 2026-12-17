"""Counterfactual language interventions on fixed, previously measured trajectories.

Retain the original visual proposal. Feed the recorded answer for exactly the new
request into the original controller. The simulator, score and camera are unchanged.
"""

from collections import Counter, defaultdict
from dataclasses import replace
from hashlib import sha256
from itertools import chain
from pathlib import Path
import argparse
import json
import lzma

from run_rua_clause import REPORT, prepare, verify
import cv2
from rua_clause.queries import schedule, context
from rua_compass.cases import generate
from rua_compass.groups import validate
from rua_compass.judge import score
from rua_compass.simulation import run
from rua_relative.pairs import replay_ask
from rua_relative.protocol import read, digest
from rua_runs import store


SPLITS = ("test", "transfer")
VARIANTS = ("zh-raw", "en-raw", "zh-scope", "en-scope")


def cross(item):
    case = item.scenario
    if item.condition != "slide":
        raise ValueError("Expected a motion")
    expected = f"{item.command} {case.changed[3]}"
    candidate = {}
    for line, mode in schedule():
        if line.style in ("en", "zh") and line.target == expected:
            text = context(line.sentence, mode)
            k = f"{line.style}-{mode}"
            candidate[k] = replace(item, scenario=replace(case, edit=text))
    if len(candidate) != 4 or not any(
        v.scenario.edit == case.edit for v in candidate.values()
    ):
        raise ValueError("Original request missing")
    return {k: candidate[k] for k in VARIANTS}


def registered(folder):
    _, _ = prepare(folder, "cpu4")
    return dict(
        signed=digest(read(folder / "protocol.json")),
        file=sha256(Path(__file__).read_bytes()).hexdigest(),
        splits=list(SPLITS),
        variants=list(VARIANTS),
        method="serial",
        questions={
            s: digest(
                [
                    {k: v.dump() for k, v in cross(x).items()}
                    for x in generate(s)
                    if x.condition == "slide"
                ]
            )
            for s in SPLITS
        },
    )


def source(folder, model, part):
    path = folder.parent / (part + "-" + model + "-fixed.json")
    origin = read(path)
    archive = path.with_suffix(".jsonl.xz")
    if sha256(archive.read_bytes()).hexdigest() != origin["sha256"]:
        raise ValueError("Changed parent trajectories")
    with lzma.open(archive) as f:
        rows = list(map(json.loads, f))
    items = generate(part)
    alias = read(folder / "protocol.json")["design"]["deployments"][model]["alias"]
    for i, g in enumerate(rows):
        validate(items[3 * i : 3 * i + 3], g, alias, False)
    pairs = list(zip(items, chain.from_iterable(rows), strict=True))
    return origin["sha256"], [
        (x, r["serial"]) for x, r in pairs if x.condition == "slide"
    ]


def before(pub, priv):
    request = pub["request"]
    end = request["tick"] + 1 if request else len(pub["commands"])
    at = priv["at"]
    if request and (not pub["result"] or pub["result"]["evidence"] != request["tick"]):
        raise ValueError("Missing evidence")
    return digest(
        dict(
            proposal=pub["proposal"],
            picture=pub["frame"],
            time=at,
            encoders=pub["actual"][:end],
            commands=pub["commands"][:end],
            poses=priv["poses"][:end],
            pictures=[
                x for x in (pub["result"] or {}).get("frames", []) if x["tick"] < end
            ],
        )
    )


def replay(item, previous, decisions):
    old = previous["public"]
    first = old["proposal"]
    actor = old["proposal_alias"]
    known = {**decisions, first["request_sha256"]: first}
    ask = replay_ask(known)
    original = before(old, previous["private"])
    entry = dict(
        index=item.scenario.index,
        layout=item.group,
        reference=original,
        prior=previous["score"],
        conditions={},
    )
    for label, example in cross(item).items():
        pub, priv = run(example, "serial", actor, ask)
        if before(pub, priv) != original:
            raise ValueError("Prior observations, commands or motion differ")
        grade = score(example, pub, priv)
        q = pub["request"]
        if q:
            if q["reply"] != decisions[q["request"]]:
                raise ValueError("Unmatched decision")
        if example.scenario.edit == item.scenario.edit:
            if bool(q) != bool(old["request"]):
                raise ValueError("Different access to evidence")
            if q and q["request"] != old["request"]["request"]:
                raise ValueError("Different baseline input")
            entry["baseline"] = label
            entry["same_reply"] = (
                not q or q["reply"]["text"] == old["request"]["reply"]["text"]
            )
            if entry["same_reply"] and digest([pub["commands"], priv, grade]) != digest(
                [old["commands"], previous["private"], previous["score"]]
            ):
                raise ValueError("Different physical outcome for unchanged replies")
        entry["conditions"][label] = dict(
            grade=grade,
            request=q["request"] if q else None,
            transcript=digest([pub, priv]),
            action=pub["result"]["code"] if pub["result"] else None,
            state=pub["state"],
            reason=pub["reason"],
        )
    return entry


def report(rows):
    if not rows or len({r["index"] for r in rows}) != len(rows):
        raise ValueError("Missing or repeated data")
    outcome = {}
    for k in VARIANTS:
        entries = [r["conditions"][k] for r in rows]
        counts = Counter()
        layouts = defaultdict(list)
        for case, data in zip(rows, entries, strict=True):
            grade = data["grade"]
            layouts[case["layout"]].append(grade["success"])
            counts["n"] += 1
            counts["requested"] += int(bool(data["request"]))
            counts["stop"] += int(data["action"] == "X")
            for f in ("success", "wrong", "false", "visible"):
                counts[f] += int(bool(grade[f]))
        if any(len(g) != 2 for g in layouts.values()):
            raise ValueError("Missing reversal")
        counts["both"] = sum(all(g) for g in layouts.values())
        outcome[k] = dict(counts)
    for left, right in (
        ("en-raw", "zh-raw"),
        ("en-raw", "en-scope"),
        ("zh-raw", "zh-scope"),
    ):
        change = {"gained": [], "lost": []}
        for row in rows:
            a, b = (
                bool(row["conditions"][k]["grade"]["success"]) for k in (left, right)
            )
            if a != b:
                change["gained" if b else "lost"].append(row["index"])
        outcome[left + " to " + right] = change
    outcome["different_reply"] = [r["index"] for r in rows if not r["same_reply"]]
    return outcome


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--model", choices=["cpu4", "gpu27"])
    ap.add_argument("--register", action="store_true")
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--replay", action="store_true")
    a = ap.parse_args()
    cv2.setNumThreads(1)
    design = registered(a.report)
    plan = a.report / "cross.json"
    if a.register:
        from datetime import datetime, timezone

        store(plan, dict(when=datetime.now(timezone.utc).isoformat(), design=design))
        print(digest(design))
        return
    if read(plan)["design"] != design or not a.model:
        raise ValueError("Missing model or changed protocol")
    answers = verify(a.report, a.model)
    decisions = {r["request_sha256"]: r for r in answers["rows"]}
    for split in SPLITS:
        parent, items = source(a.report, a.model, split)
        dest = a.report / f"motion-{split}-{a.model}.json"
        provenance = dict(
            archive=parent, decisions=digest(answers), plan=digest(read(plan))
        )
        if a.write or a.replay:
            rows = []
            for item, old in items:
                rows.append(replay(item, old, decisions))
                print(split, item.scenario.index, flush=True)
            data = dict(provenance=provenance, rows=rows, summary=report(rows))
            if a.write:
                store(dest, data)
            if digest(read(dest)) != digest(data):
                raise ValueError("Physical replay differs")
        result = read(dest)
        if (
            result["provenance"] != provenance
            or len(result["rows"]) != len(items)
            or result["summary"] != report(result["rows"])
        ):
            raise ValueError("Changed report")
        for (item, old), row in zip(items, result["rows"], strict=True):
            if (
                item.scenario.index != row["index"]
                or before(old["public"], old["private"]) != row["reference"]
            ):
                raise ValueError("Unmatched layout")
        print(split, result["summary"], flush=True)


if __name__ == "__main__":
    main()
