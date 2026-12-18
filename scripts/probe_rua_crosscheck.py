"""Read back the requested operation family and localize objects on two scales."""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
from itertools import permutations
import json
from math import dist
import os
from pathlib import Path

from probe_rua_terms import (
    REPORT,
    HERE,
    check,
    checkpoint,
    digest,
    fingerprint,
    mark,
    picture,
    read,
    setting,
    survey,
)
from probe_rua_grounding import source
from rua_capcheck.planner import decide
from rua_closeview import boxes
from rua_dojo.arm import Blocked
from rua_uncover.protocol import source_tree


def measure(text, case, flip):
    try:
        found = boxes.read(text, flip)
    except Blocked as exc:
        return dict(reason=str(exc), matched=False)
    if len(found) != len(case["centres"]):
        return dict(reason="count", matched=False)
    score = min(
        max(dist(p[:2], q) for p, q in zip(found, order, strict=True))
        for order in permutations(case["centres"])
    )
    return dict(max_pixels=round(score, 3), matched=score <= 10)


def run(a):
    _, rgb, board, _ = survey()
    src = REPORT / "contract-probe"
    registry = read(src / "protocol.json")
    old = src / "answers.jsonl"
    prior = list(map(json.loads, old.read_text().splitlines()))
    assert len(prior) == len(registry["cases"]) == 58
    cases = [x for x in source() if x["view"].split("-")[0] in ("objects", "patterns")]
    for module in ("rua_capcheck", "rua_grounding", "rua_closeview"):
        registry["sources"].update(source_tree(HERE / module))
    for f in (Path(__file__), HERE / "probe_rua_grounding.py"):
        registry["sources"]["scripts/" + f.name] = sha256(f.read_bytes()).hexdigest()
    registry.update(
        probe="independent-1", prefix=sha256(old.read_bytes()).hexdigest(), views=cases
    )
    stamp = digest(registry)
    print("Registration", stamp, flush=True)
    if a.register:
        return
    out = REPORT / "crosscheck-probe"
    log = out / "answers.jsonl"
    if a.generate or a.resume:
        assert stamp in (REPORT / "PLAN.md").read_text()
        local = Path(os.environ["RUA_SERVER"])
        checkpoint.verify("27b", local)
        stats = check(local)
        assert stats["setting"] == setting()
        if a.generate:
            out.mkdir()
            (out / "protocol.json").write_text(
                json.dumps(registry, ensure_ascii=False) + "\n"
            )
            (out / "study.json").write_text(json.dumps(stats) + "\n")
            log.touch(exist_ok=False)
    assert digest(read(out / "protocol.json")) == stamp
    assert read(out / "study.json")["setting"] == setting()
    before = log.read_bytes()
    assert not before or before.endswith(b"\n")
    data = list(map(json.loads, before.splitlines()))
    counts = Counter()

    def validate(i, row, group):
        if i < len(data):
            assert row == data[i]
        else:
            assert a.generate or a.resume
            with log.open("a") as stream:
                print(json.dumps(row, allow_nan=False, ensure_ascii=False), file=stream)
        print(i, group, row["result"], flush=True)
        counts[(group, str(row["result"]))] += 1

    for i, (words, motion, mode) in enumerate(registry["cases"]):
        fixed = {k: v for k, v in prior[i]["replies"].items() if k != "coverage"}
        if i < len(data):
            answers = data[i]["replies"]
        else:
            assert a.generate or a.resume
            answers = defaultdict(lambda: None, fixed)
        plan, used = decide(rgb, board, words, "27b", log=answers)
        assert all(used[k] == r for k, r in fixed.items())
        row = dict(
            case=i,
            replies=used,
            program=plan.receipt() if plan else None,
            result=mark(motion, mode, plan),
        )
        validate(i, row, "original" if i < 30 else "layout" if i < 40 else "extra")
    j = len(prior)
    for flip in (False, True):
        for case in cases:
            args = (picture(case["view"]), case["text"], "27b", flip)
            if j < len(data):
                receipt = data[j]["answer"]
            else:
                assert a.generate or a.resume
                receipt = boxes.propose(*args)
            body, image = boxes.packet(*args)
            assert (
                receipt["request_sha256"] == fingerprint(body)
                and receipt["image_sha256"] == image
            )
            assert (
                receipt["sent"] <= receipt["first"] <= receipt["end"]
                and receipt["output_tokens"] > 0
            )
            result = measure(receipt["text"], case, flip)
            validate(
                j,
                dict(
                    view=case["view"],
                    mirror=flip,
                    answer=receipt,
                    result=result["matched"],
                    measurement=result,
                ),
                "mirror" if flip else "crop",
            )
            j += 1
    assert len(log.read_text().splitlines()) == j and log.read_bytes().startswith(
        before
    )
    print(dict(counts))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    for option in ("--register", "--generate", "--resume"):
        group.add_argument(option, action="store_true")
    run(parser.parse_args())
