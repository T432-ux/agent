"""Re-use the authenticated development prefix. Audit previously unasked decisions."""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
import os
from pathlib import Path
from unittest.mock import patch

from probe_rua_terms import REPORT, HERE, check, checkpoint, digest, mark, read, survey
from rua_contract.planner import decide
from rua_uncover.protocol import source_tree

# These are independent additional requirements. None are supplied to the policy in advance.
EXTRA = (
    ("交换左右两块，然后把桌灯关掉。", "reject", "off"),
    (
        "Put the left cube on the unused mat and then take a photo of it.",
        "reject",
        "off",
    ),
    ("Switch the two blocks, then turn the dial clockwise.", "reject", "off"),
    ("先把右块放空垫，再把右块翻个面。不要按键。", "reject", "off"),
    ("Place the right block on the spare pad, then press twice.", "reject", "off"),
    ("左块必须始终留在原位。把左右两块进行交换。", "reject", "off"),
    (
        "Swap the cubes while keeping the button continuously depressed.",
        "reject",
        "off",
    ),
    ("Swap the blocks, but neither of them may ever be lifted.", "reject", "off"),
    (
        "把右边的块挪到空垫，左块放到原来右块的位置。做完这两次就停下，别按键。",
        "RL",
        "off",
    ),
    (
        "Use the spare spot to exchange the blocks. Begin with the right-hand one. Press one time only when finished.",
        "RLR",
        "end",
    ),
    (
        "Leave the cube on your left alone. Move the other cube onto the empty pad without using any controls.",
        "R",
        "off",
    ),
    ("用空位给两个方块换个位置。每次放下一块都要按键确认。", "either", "each"),
)


def run(args):
    spec, rgb, board, _ = survey()
    root = REPORT / "contract-probe"
    previous = REPORT / "terms-probe/answers.jsonl"
    n = len(spec["cases"])
    prefix = list(map(json.loads, previous.read_text().splitlines()[:n]))
    assert len(prefix) == n == 46
    spec["cases"] += list(EXTRA)
    spec["sources"].update(source_tree(HERE / "rua_contract"))
    spec["sources"]["scripts/" + Path(__file__).name] = sha256(
        Path(__file__).read_bytes()
    ).hexdigest()
    spec.update(probe="contract-1", prefix=sha256(previous.read_bytes()).hexdigest())
    stamp = digest(spec)
    print("Registration", stamp, flush=True)
    if args.register:
        return
    file = root / "answers.jsonl"
    if args.generate:
        assert stamp in (REPORT / "PLAN.md").read_text()
        server = Path(os.environ["RUA_SERVER"])
        checkpoint.verify("27b", server)
        status = check(server)
        assert status["setting"] == spec["placement"]
        root.mkdir()
        (root / "study.json").write_text(json.dumps(status) + "\n")
        (root / "protocol.json").write_text(json.dumps(spec, ensure_ascii=False) + "\n")
        with file.open("x") as stream:
            for j, (words, route, mode) in enumerate(spec["cases"]):
                prior = prefix[j]["replies"] if j < n else {}
                log = defaultdict(lambda: None, prior)
                plan, record = decide(rgb, board, words, "27b", log=log)
                value = mark(route, mode, plan)
                row = dict(
                    case=j,
                    prior=len(prior),
                    replies=record,
                    program=plan.receipt() if plan else None,
                    result=value,
                )
                print(
                    json.dumps(row, allow_nan=False, ensure_ascii=False),
                    file=stream,
                    flush=True,
                )
                print(j, value, flush=True)
    assert digest(read(root / "protocol.json")) == stamp
    assert read(root / "study.json")["setting"] == spec["placement"]
    groups = Counter()
    lines = list(map(json.loads, file.read_text().splitlines()))
    with patch("socket.socket.connect", side_effect=AssertionError("Offline")):
        for j, (row, (text, route, mode)) in enumerate(
            zip(lines, spec["cases"], strict=True)
        ):
            prior = prefix[j]["replies"] if j < n else {}
            plan, record = decide(rgb, board, text, "27b", log=row["replies"])
            assert all(record[k] == r for k, r in prior.items())
            assert row == dict(
                case=j,
                prior=len(prior),
                replies=record,
                program=plan.receipt() if plan else None,
                result=mark(route, mode, plan),
            )
            groups[
                (
                    "early"
                    if j < 30
                    else "layout"
                    if j < 40
                    else "extra"
                    if j < 46
                    else "added",
                    row["result"],
                )
            ] += 1
    print("Checked", dict(groups))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--register", action="store_true")
    choice.add_argument("--generate", action="store_true")
    run(parser.parse_args())
