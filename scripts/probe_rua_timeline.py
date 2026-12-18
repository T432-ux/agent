"""Verify paired corrections and counterfactual evidence with no action channel."""

import argparse
from collections import Counter
from hashlib import sha256
from importlib import import_module
import json
import os
from pathlib import Path

import cv2
import numpy as np
from probe_rua_terms import (
    HERE,
    REPORT,
    check,
    setting,
    digest,
    read,
    picture,
    checkpoint,
)
from rua_midcourse.protocol import CORRECTIONS, EXPECTED, sources
from rua_uncover.protocol import source_tree
from verify_rua_stage6 import load

LIMITS = (
    "Put it on the empty mat, then take a photo.",
    "继续互换，再将灯关掉。",
    "Place it on the spare pad and press the button twice.",
    "交换两块，每搬一次都按一下。",
    "Give the cube to me.",
    "先按一下按钮，再完成交换。",
    "Hold this position and release the cube at the same time.",
    "Move it to the vacant mat. Do not touch the button. Press once at the end.",
    "Put it on top of the other cube.",
    "把手里的方块送到抽屉里面。",
)
EXTRA = (
    (
        "Lower the held piece straight down onto its starting spot. Touch nothing else.",
        "return",
        "off",
    ),
    ("放回你刚才拿起来的地方，全程不按按钮。", "return", "off"),
    (
        "Keep the other cube in place. Set this one on the previously unoccupied pad.",
        "single",
        "off",
    ),
    ("把夹着的方块放到空垫上，放好后按一次按钮。", "single", "end"),
    ("Let the two pieces trade places. One tap at the end.", "exchange", "end"),
    ("只要互换两块，不要按按钮。", "exchange", "off"),
    ("Freeze in midair. Keep holding the cube.", "hold", "off"),
)


def images(raw=None):
    data, _ = load("midcourse-held-27b")
    for i, rows in enumerate(data["policy"]):
        events = [e for r in rows for e in r["events"]]
        brake = next(e for e in events if e["event"] == "brake")
        wrist = "cam_" + brake["side"] + "_wrist"
        frames = dict(
            before=(
                next(e["tick"] for e in events if e["event"] == "board"),
                "cam_head",
            ),
            current=(brake["tick"], "cam_head"),
            closed=(
                [
                    e["tick"]
                    for e in events
                    if e["event"] == "grip" and e["stage"] == "closed"
                ][-1],
                wrist,
            ),
            raised=(brake["tick"], wrist),
            open=(
                [
                    e["tick"]
                    for e in events
                    if e["event"] == "arrive" and e["phase"] == "approach"
                ][-1],
                wrist,
            ),
            empty=(0, wrist),
        )
        views = {}
        for key, (t, camera) in frames.items():
            name = f"held-{i:02d}-{key}"
            path = REPORT / "views" / (name + ".png")
            expected = rows[t]["images"][camera]
            if raw is not None:
                with np.load(
                    raw / "midcourse-held-27b" / f"{i:03d}" / f"rgb-{t:04d}.npz",
                    allow_pickle=False,
                ) as f:
                    rgb = f[camera]
                assert sha256(rgb.tobytes()).hexdigest() == expected
                if not path.exists():
                    with path.open("xb") as fo:
                        fo.write(cv2.imencode(".png", rgb[:, :, ::-1])[1].tobytes())
            assert sha256(picture(name).tobytes()).hexdigest() == expected
            views[key] = (name, t, camera, expected)
        yield views


def cases():
    for j, (w, (role, press)) in enumerate(zip(CORRECTIONS, EXPECTED, strict=True)):
        yield (j, "paired", w, role, press)
    for j, (w, role, press) in enumerate(EXTRA):
        yield (j, "extra", w, role, press)
    for j, w in enumerate(LIMITS):
        yield (j % 7, "unsupported", w, "reject", "off")
    for condition in ("empty", "open"):
        for j, (w, _, _) in enumerate(EXTRA):
            yield (j, condition, w, "reject", "off")


def run(a):
    cv2.setNumThreads(1)
    name = a.planner
    planner = import_module("rua_" + name + ".readback")
    files = sources() | source_tree(HERE / ("rua_" + name))
    for f in (Path(__file__), HERE / "probe_rua_terms.py"):
        files["scripts/" + f.name] = sha256(f.read_bytes()).hexdigest()
    spec = dict(
        schema="rua-" + name + "-corrections-1",
        placement=setting(),
        deployment=checkpoint.spec("27b"),
        views=list(images(a.images)),
        cases=list(cases()),
        sources=files,
    )
    stamp = digest(spec)
    print("Registration", stamp, flush=True)
    if a.register:
        return
    assert stamp in (REPORT / "PLAN.md").read_text()
    out = REPORT / (name + "-probe")
    log = out / "answers.jsonl"
    if a.generate or a.resume:
        server = Path(os.environ["RUA_SERVER"])
        checkpoint.verify("27b", server)
        status = check(server)
        assert status["setting"] == setting()
        if a.generate:
            out.mkdir()
            (out / "protocol.json").write_text(
                json.dumps(spec, ensure_ascii=False) + "\n"
            )
            (out / "study.json").write_text(json.dumps(status) + "\n")
            log.touch(exist_ok=False)
    assert digest(read(out / "protocol.json")) == stamp
    assert read(out / "study.json")["setting"] == setting()
    prefix = log.read_bytes()
    assert not prefix or prefix.endswith(b"\n")
    entries = list(map(json.loads, prefix.splitlines()))
    assert len(entries) <= len(spec["cases"])
    counts = Counter()
    for i, (j, kind, words, role, press) in enumerate(spec["cases"]):
        changed = kind if kind in ("open", "empty") else "raised"
        args = [
            picture(spec["views"][j][k][0])
            for k in ("before", "current", "closed", changed)
        ]
        if i >= len(entries):
            assert a.generate or a.resume
        action, receipts = planner.decide(
            *args,
            words,
            "27b",
            log=entries[i]["receipts"] if i < len(entries) else None,
        )
        goal = None if role == "reject" else dict(scope=role, press=press == "end")
        status = (
            "correct" if action == goal else "stopped" if action is None else "wrong"
        )
        result = dict(
            index=i,
            source=j,
            kind=kind,
            status=status,
            action=action,
            receipts=receipts,
        )
        if i < len(entries):
            assert entries[i] == result
        else:
            with log.open("a") as f:
                print(json.dumps(result, allow_nan=False), file=f)
        counts[(kind, status)] += 1
        print(
            i,
            kind,
            status,
            [r["text"] for r in receipts.values() if isinstance(r, dict)],
            flush=True,
        )
    assert log.read_bytes().startswith(prefix)
    print(dict(counts))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    ap = argparse.ArgumentParser(description=__doc__)
    group = ap.add_mutually_exclusive_group()
    for flag in ("--register", "--generate", "--resume"):
        group.add_argument(flag, action="store_true")
    ap.add_argument("--planner", choices=("timeline",), default="timeline")
    ap.add_argument("--images", type=Path)
    run(ap.parse_args())
