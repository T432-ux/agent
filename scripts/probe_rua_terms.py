"""Test final-state agreement and skill routing on fixed public images, without motion."""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
import lzma
import os
from pathlib import Path
from unittest.mock import patch

from probe_rua_constraints import HERE, checkpoint, digest, fingerprint, protocol
from probe_rua_horizon import items
from rua_dojo.protocol import read
from rua_intent_checks.cases import mark
from rua_layout import board as geometry
from rua_pact.planner import veto
from rua_resident.setting import check, setting
from rua_six_audit.grade import REPORT, requests
from rua_stage6.score import FRESH
from rua_steady.protocol import sources
from rua_terms import planner, selector

CHECKS = (
    (
        "Leave both cubes untouched and move the left cube onto the spare pad.",
        "reject",
        "off",
    ),
    ("把右块放到空垫，放好后把按钮拧九十度。", "reject", "off"),
    ("Exchange their positions, then close the drawer.", "reject", "off"),
    ("Don't move either block. Swap them anyway.", "reject", "off"),
    (
        "Place the left block atop the right one, then move the stack onto the spare mat.",
        "reject",
        "off",
    ),
    ("把左块挪上空垫，放好之后不许按按钮，同时必须按一下按钮。", "reject", "off"),
)


def picture(name):
    import cv2

    rgb = cv2.imread(str(REPORT / "views" / (name + ".png")))
    return rgb[:, :, ::-1].copy()


def snapshots():
    for key, label, correct in (
        ("layout", "steady-fresh-27b", "G"),
        ("pickup", "forms-pickup-new-27b", "H"),
        ("assembly", "forms-stack-new-27b", "S"),
    ):
        folder = REPORT / label
        data = json.loads(lzma.decompress((folder / "episodes.jsonl.xz").read_bytes()))
        for j, rows in enumerate(data["policy"]):
            name = f"{key}-{j:02d}"
            sha = sha256(picture(name).tobytes()).hexdigest()
            assert sha == rows[0]["images"]["cam_head"]
            initial = next(
                (
                    e["response"]["text"]
                    for e in rows[0]["events"]
                    if e["event"] == "select"
                ),
                "veto",
            )
            expected = (
                "reject" if key == "layout" and FRESH[j][0] == "reject" else correct
            )
            yield (name, sha, rows[0]["instruction"], expected, initial)


def survey():
    import cv2

    cv2.setNumThreads(1)
    rgb = picture("planning-00")
    board = geometry.perceive(rgb)
    cases = (
        items()
        + [(w, *key) for w, key in zip(requests()["fresh"][1:], FRESH[1:], strict=True)]
        + list(CHECKS)
    )
    inputs = list(snapshots())
    old = REPORT / "spancheck-gpu-probe/answers.jsonl"
    stored = list(map(json.loads, old.read_text().splitlines()))
    assert len(stored) == 30 and len(cases) == 46
    spec = protocol("terms", [(0, rgb, board)])
    spec["sources"].update(sources())
    for f in (Path(__file__), HERE / "probe_rua_horizon.py"):
        spec["sources"][str(f.resolve().relative_to(HERE.parent))] = sha256(
            f.read_bytes()
        ).hexdigest()
    spec.update(
        cases=cases,
        probe="terms-1",
        placement=setting(),
        selections=inputs,
        reused=sha256(old.read_bytes()).hexdigest(),
    )
    return spec, rgb, board, stored


def run(args):
    spec, rgb, board, stored = survey()
    stamp = digest(spec)
    print("Registration", stamp, flush=True)
    if args.register:
        return
    report = REPORT / "terms-probe"
    output = report / "answers.jsonl"
    if args.generate:
        assert stamp in (REPORT / "PLAN.md").read_text()
        endpoint = Path(os.environ["RUA_SERVER"])
        checkpoint.verify("27b", endpoint)
        memory = check(endpoint)
        assert memory["setting"] == spec["placement"]
        report.mkdir()
        (report / "study.json").write_text(json.dumps(memory) + "\n")
        (report / "protocol.json").write_text(
            json.dumps(spec, ensure_ascii=False) + "\n"
        )
        with output.open("x") as log:
            for i, (text, motion, mode) in enumerate(spec["cases"]):
                # Reuse every previously signed answer to identical questions.
                # Missing checks alone can issue a new request.
                prior = stored[i]["replies"] if i < len(stored) else {}
                plan, detail = planner.decide(
                    rgb, board, text, "27b", log=defaultdict(lambda: None, prior)
                )
                assert all(detail[k] == r for k, r in prior.items())
                result = mark(motion, mode, plan)
                row = dict(
                    case=i,
                    prior=len(prior),
                    replies=detail,
                    program=plan.receipt() if plan else None,
                    result=result,
                )
                print(
                    json.dumps(row, ensure_ascii=False, allow_nan=False),
                    file=log,
                    flush=True,
                )
                print(i, result, flush=True)
            for name, _, words, _, _ in spec["selections"]:
                choice = (
                    None
                    if veto(words)
                    else selector.choose(picture(name), words, "27b")
                )
                print(
                    json.dumps(dict(name=name, answer=choice), allow_nan=False),
                    file=log,
                    flush=True,
                )
                print(name, choice and choice["text"], flush=True)
    assert digest(read(report / "protocol.json")) == stamp
    assert read(report / "study.json")["setting"] == setting()
    rows = list(map(json.loads, output.read_text().splitlines()))
    counts = Counter()
    routed = Counter()
    split = len(spec["cases"])
    with patch("socket.socket.connect", side_effect=AssertionError("Offline audit")):
        for j, (row, (words, route, freq)) in enumerate(
            zip(rows[:split], spec["cases"], strict=True)
        ):
            plan, replies = planner.decide(rgb, board, words, "27b", log=row["replies"])
            prior = stored[j]["replies"] if j < len(stored) else {}
            assert all(replies[k] == r for k, r in prior.items())
            assert row == dict(
                case=j,
                prior=len(prior),
                replies=replies,
                program=plan.receipt() if plan else None,
                result=mark(route, freq, plan),
            )
            counts[
                ("prior" if j < 30 else "new" if j < 40 else "extra", row["result"])
            ] += 1
        for row, (name, _, words, goal, initial) in zip(
            rows[split:], spec["selections"], strict=True
        ):
            assert row["name"] == name
            answer = row["answer"]
            assert (answer is None) == veto(words)
            if answer is not None:
                packet, sha = selector.packet(picture(name), words, "27b")
                assert (
                    fingerprint(packet) == answer["request_sha256"]
                    and answer["image_sha256"] == sha
                )
                assert answer["sent"] <= answer["first"] <= answer["end"]
            current = answer["text"] if answer else "veto"
            routed[(goal, initial, current)] += 1
    print("Planning", dict(counts))
    print("Selector (expected, old, new)", dict(routed))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--generate", action="store_true")
    group.add_argument("--register", action="store_true")
    run(parser.parse_args())
