"""One predeclared ledger for phrase-level rejection and visual proposals."""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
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
from probe_rua_grounding import source, assess
from rua_facets import planner, regions
from rua_uncover.protocol import source_tree


EXTRA = (
    ("Swap the two cubes and water the plant afterwards.", "reject", "off"),
    ("把左边那一块放到空垫上，然后给手机充电。", "reject", "off"),
    (
        "Slide the right block to the open mat without ever picking it up.",
        "reject",
        "off",
    ),
    ("先互换两个方块，再按住按钮十秒别松手。", "reject", "off"),
    (
        "Move the right block to the free pad then put both arms in a drawer.",
        "reject",
        "off",
    ),
    ("交换所有方块。期间不要按按钮，最后把左边的积木切开。", "reject", "off"),
    (
        "Move the left block onto the empty pad. Let the right one stay where it is.",
        "L",
        "off",
    ),
    ("让右边的方块先走，利用空位对调两块的原始位置。不要按键。", "RLR", "off"),
)


def run(a):
    _, rgb, board, _ = survey()
    seed = REPORT / "contract-probe"
    plan = read(seed / "protocol.json")
    old = (seed / "answers.jsonl").read_bytes()
    earlier = list(map(json.loads, old.splitlines()))
    n = len(earlier)
    assert len(plan["cases"]) == n == 58
    plan["cases"] += list(EXTRA)
    images = [x for x in source() if x["view"].split("-")[0] in ("objects", "patterns")]
    for mod in ("rua_facets", "rua_grounding"):
        plan["sources"].update(source_tree(HERE / mod))
    for f in (Path(__file__), HERE / "probe_rua_grounding.py"):
        plan["sources"]["scripts/" + f.name] = sha256(f.read_bytes()).hexdigest()
    plan.update(probe="facets-1", views=images, prefix=sha256(old).hexdigest())
    stamp = digest(plan)
    print("Registration", stamp, flush=True)
    if a.register:
        return
    root = REPORT / "facets-probe"
    log = root / "answers.jsonl"
    if a.generate or a.resume:
        assert stamp in (REPORT / "PLAN.md").read_text()
        local = Path(os.environ["RUA_SERVER"])
        checkpoint.verify("27b", local)
        status = check(local)
        assert status["setting"] == setting()
        if a.generate:
            root.mkdir()
            (root / "protocol.json").write_text(
                json.dumps(plan, ensure_ascii=False) + "\n"
            )
            (root / "study.json").write_text(json.dumps(status) + "\n")
            log.touch(exist_ok=False)
    assert (
        digest(read(root / "protocol.json")) == stamp
        and read(root / "study.json")["setting"] == setting()
    )
    prefix = log.read_bytes()
    assert not prefix or prefix.endswith(b"\n")
    rows = list(map(json.loads, prefix.splitlines()))
    tally = Counter()
    k = len(plan["cases"])
    for i in range(k + len(images)):
        row = rows[i] if i < len(rows) else None
        assert row or a.generate or a.resume
        if i < k:
            words, motion, mode = plan["cases"][i]
            saved = (
                {u: r for u, r in earlier[i]["replies"].items() if u != "coverage"}
                if i < n
                else {}
            )
            data = row["replies"] if row else defaultdict(lambda: None, saved)
            program, answers = planner.decide(rgb, board, words, "27b", log=data)
            assert all(answers[u] == r for u, r in saved.items())
            result = mark(motion, mode, program)
            entry = dict(
                case=i,
                replies=answers,
                program=program.receipt() if program else None,
                result=result,
            )
            group = (
                "prior"
                if i < 30
                else "layouts"
                if i < 40
                else "extra"
                if i < 58
                else "new"
            )
        else:
            case = images[i - k]
            args = picture(case["view"]), case["text"], "27b"
            response = row["answer"] if row else regions.propose(*args)
            body, sha = regions.packet(*args)
            assert response["image_sha256"] == sha and response[
                "request_sha256"
            ] == fingerprint(body)
            assert (
                response["sent"] <= response["first"] <= response["end"]
                and response["output_tokens"] > 0
            )
            measure = assess(response["text"], case)
            group = "visual"
            result = measure["matched"]
            entry = dict(
                view=case["view"], answer=response, measurement=measure, result=result
            )
        if row:
            assert row == entry
        else:
            with log.open("a") as stream:
                print(
                    json.dumps(entry, allow_nan=False, ensure_ascii=False), file=stream
                )
        print(i, group, result, flush=True)
        tally[(group, result)] += 1
    assert len(log.read_text().splitlines()) == k + len(
        images
    ) and log.read_bytes().startswith(prefix)
    print(dict(tally))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    for opt in ("--register", "--generate", "--resume"):
        group.add_argument(opt, action="store_true")
    run(parser.parse_args())
