"""Audit local edge recovery on actual pre-recorded images. Never sends a command."""

import argparse
from collections import Counter
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import sys

import cv2
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path[:0] = [
    str(p) for p in (HERE.parent / "src", HERE / "rua_stream", HERE / "rua_transfer")
]
from rua_dojo.arm import Blocked  # noqa: E402
from rua_layout import board  # noqa: E402
from rua_visible_arc.measure import rim, verify  # noqa: E402

BATCHES = ("compose-new-27b", "turns-known-27b", "turns-new-27b", "turns-requests-27b")
OUT = HERE.parent / "docs/agent-rua/stage5/edges"


def frames(d):
    rows = [json.loads(s) for s in (d / "policy.jsonl").read_text().splitlines()]

    def image(r):
        with np.load(d / f"rgb-{r['tick']:04d}.npz", allow_pickle=False) as f:
            rgb = f["cam_head"]
        assert sha256(rgb.tobytes()).hexdigest() == r["images"]["cam_head"]
        return rgb

    start = state = None
    for r in rows:
        snapshot = None
        for e in r["events"]:
            if e["event"] == "board":
                start = board.perceive(image(r))
                state = list(start.state)
                assert state == e["state"]
            if e["event"] == "transfer":
                assert state == e["locations"]
                state[e["item"]] = e["destination"]
            if e["event"] in ("occupancy", "reobserve"):
                # The same tick may start the next transfer after verifying this one.
                if e["event"] == "occupancy":
                    assert e["locations"] == state
                snapshot = tuple(state)
            if e["event"] == "reason" and e["reason"] in (
                "Cannot reidentify a physical pad",
                "No stable pad identification after waiting",
                "Piece pose or appearance disagrees with assignment",
                "Measured occupancy disagrees with transfer",
            ):
                snapshot = tuple(state)
        if snapshot is not None:
            assert r["saved"]
            yield r["tick"], image(r), start, snapshot


def measure(rgb, b, state):
    try:
        board.verify(rgb, b, state)
        before = "ok"
    except Blocked as exc:
        before = str(exc)
    try:
        _, evidence = verify(rgb, b, state)
        after = "ok"
    except Blocked as exc:
        after, evidence = str(exc), []
    # Keep the RGB unchanged. Look for the same disk where there is bare table
    # or point the reference nine pixels away from the true centre.
    failures = []
    for site, p in enumerate(b.pads):
        for dx, dy in ((0, -96), (9, 0)):
            u, v = p.centre[0] + dx, p.centre[1] + dy
            probe = replace(
                p,
                centre=(u, v),
                xy=tuple(board.surface([u + 0.5, v + 0.5], board.PLANE)),
            )
            try:
                rim(rgb, probe)
                failures.append((site, dx, dy))
            except Blocked:
                pass
    # A different vacancy can be checked visually. Exchanging two identical
    # objects in place cannot be detected from one image and is not tested here.
    wrong = []
    if before != "ok":
        for vacant in set(range(len(b.pads))) - set(state):
            for j in range(len(state)):
                wrong_state = list(state)
                wrong_state[j] = vacant
                try:
                    verify(rgb, b, wrong_state)
                    wrong.append((vacant, j))
                except Blocked:
                    pass
    return dict(
        image=sha256(rgb.tobytes()).hexdigest(),
        before=before,
        after=after,
        recovered=evidence,
        control_count=2 * len(b.pads),
        control_hits=failures,
        wrong_requests=(len(b.pads) - len(state)) * len(state) if before != "ok" else 0,
        wrong_pass=wrong,
    )


def run(root, labels=BATCHES):
    cv2.setNumThreads(1)
    output = {}
    for label in labels:
        snapshots = []
        for i in range(10):
            path = root / label / f"{i:03d}"
            for tick, rgb, b, state in frames(path):
                snapshots.append(dict(layout=i, tick=tick, **measure(rgb, b, state)))
        counts = Counter((x["before"], x["after"]) for x in snapshots)
        print(
            label,
            len(snapshots),
            dict(counts),
            "control hits",
            sum(len(r["control_hits"]) for r in snapshots),
            "wrong vacancy passes",
            sum(len(r["wrong_pass"]) for r in snapshots),
            flush=True,
        )
        output[label] = snapshots
    return output


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--local", type=Path, required=True)
    args.add_argument("--report", type=Path, default=OUT)
    args.add_argument("--write", action="store_true")
    a = args.parse_args()
    values = run(a.local)
    serialized = (
        json.dumps(values, sort_keys=True, allow_nan=False, separators=(",", ":"))
        + "\n"
    ).encode()
    file = a.report / "outcomes.json"
    if a.write:
        a.report.mkdir(exist_ok=True, parents=True)
        with file.open("xb") as f:
            f.write(serialized)
    assert file.read_bytes() == serialized
