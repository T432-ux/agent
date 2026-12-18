"""Measure the wrist judgement once per distinct pair. Reuse exact text receipts."""

import argparse
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import cv2

from probe_rua_timeline import (
    HERE,
    REPORT,
    checkpoint,
    digest,
    picture,
    read,
    images,
    cases,
    setting,
    check,
    sources,
    source_tree,
)
from rua_paired.readback import visual
from rua_sighting.readback import agree, operation, state
from rua_facts.planner import answer
from rua_revised.sameness import consistency


def run(args):
    cv2.setNumThreads(1)
    old = REPORT / "sighting-probe"
    shared = read(old / "protocol.json")
    assert digest(shared) in (REPORT / "PLAN.md").read_text()
    prior = (old / "answers.jsonl").read_bytes()
    historical = list(map(json.loads, prior.splitlines()))
    assert len(historical) == len(shared["cases"]) == 38
    files = (
        sources()
        | source_tree(HERE / "rua_paired")
        | source_tree(HERE / "rua_sighting")
    )
    for p in [
        Path(__file__).resolve(),
        HERE / "probe_rua_timeline.py",
        HERE / "rua_revised/sameness.py",
    ]:
        files[str(p.relative_to(HERE.parent))] = sha256(p.read_bytes()).hexdigest()
    views = list(images())
    spec = dict(
        schema="rua-paired-1",
        model=checkpoint.spec("27b"),
        placement=setting(),
        sources=files,
        views=views,
        order=["raised", "open", "empty"],
        cases=list(cases()),
        language=sha256(prior).hexdigest(),
    )
    assert digest(spec["cases"]) == digest(shared["cases"]) and digest(views) == digest(
        shared["views"]
    )
    stamp = digest(spec)
    print("Registration", stamp, flush=True)
    if args.register:
        return
    assert stamp in (REPORT / "PLAN.md").read_text()
    output = REPORT / "paired-probe"
    log = output / "answers.jsonl"
    if args.generate or args.resume:
        server = Path(os.environ["RUA_SERVER"])
        checkpoint.verify("27b", server)
        memory = check(server)
        if args.generate:
            output.mkdir()
            (output / "protocol.json").write_text(
                json.dumps(spec, ensure_ascii=False) + "\n"
            )
            (output / "study.json").write_text(json.dumps(memory) + "\n")
            log.touch(exist_ok=False)
    assert (
        digest(read(output / "protocol.json")) == stamp
        and read(output / "study.json")["setting"] == setting()
    )
    prefix = log.read_bytes()
    assert not prefix or prefix.endswith(b"\n")
    decisions = list(map(json.loads, prefix.splitlines()))
    assert len(decisions) <= 21
    known = {}
    counts = Counter()
    for condition in spec["order"]:
        for i, photos in enumerate(views):
            before, now = [picture(photos[k][0]) for k in ("closed", condition)]
            body, key = visual(before, now, "27b")
            index = len(known)
            if index >= len(decisions) and not (args.generate or args.resume):
                raise ValueError("Incomplete pair list")
            receipt = answer(
                body,
                "27b",
                decisions[index]["receipt"] if index < len(decisions) else None,
            )
            proof = consistency(before, now)
            row = dict(
                source=i,
                condition=condition,
                view=key,
                receipt=receipt,
                appearance=proof,
            )
            if index < len(decisions):
                assert decisions[index] == row
            else:
                with log.open("a") as f:
                    print(json.dumps(row, allow_nan=False), file=f)
            known[i, condition] = row
            counts[condition, receipt["text"], proof["stable"]] += 1
            print(i, condition, receipt["text"], proof["stable"], flush=True)
    assert log.read_bytes().startswith(prefix)
    print(dict(counts))
    grades = Counter()
    for (i, kind, words, role, press), entry in zip(
        spec["cases"], historical, strict=True
    ):
        condition = kind if kind in ("empty", "open") else "raised"
        assert (i, kind) == (entry["source"], entry["kind"])
        chosen = known[i, condition]
        first = answer(operation(words, "27b"), "27b", entry["receipts"]["operation"])
        second = answer(state(words, "27b"), "27b", entry["receipts"]["final"])
        proposal = agree(
            dict(visual=chosen["receipt"], operation=first, final=second), words
        )
        goal = None if role == "reject" else dict(scope=role, press=press == "end")
        allowed = proposal if chosen["appearance"]["stable"] else None
        grades[
            kind,
            "correct" if allowed == goal else "stopped" if allowed is None else "wrong",
        ] += 1
    print(dict(grades))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions are required")
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    for flag in ("--register", "--generate", "--resume"):
        group.add_argument(flag, action="store_true")
    run(parser.parse_args())
