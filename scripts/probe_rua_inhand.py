"""Replay signed, pre-descent X5 wrist observations and then reveal physical errors."""

import argparse
from collections import Counter
import csv
from hashlib import sha256
from io import StringIO
import json
import lzma
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
from report_rua_placement import moves
from rua_inhand.witness import Watch, aperture, edge

ROOT = Path(__file__).resolve().parents[1]
HISTORY = ROOT / "docs/agent-rua/stage5"
DEV = ("requests", "turns-requests", "button-veto", "upright")
TRANSFER = ("pending", "recall")


def load(group):
    base = HISTORY / group
    archive = base / "episodes.jsonl.xz"
    registry = json.loads((base / "study.json").read_bytes())
    assert sha256(archive.read_bytes()).hexdigest() == registry["sha256"]
    batches = list(map(json.loads, lzma.decompress(archive.read_bytes()).splitlines()))
    assert len(batches) == 1 and [batches[0][0]] == registry["groups"]
    name, _, _, sessions, _, _, journals = batches[0]
    cursor = 0
    for i, journal in enumerate(journals):
        inputs = journal[:-1]
        if group in TRANSFER:
            if not any(x["generation"] == 1 for x in inputs):
                cursor += 1
                continue
            cursor += 1
            inputs = [x for x in inputs if x["generation"] == 1]
        rows = sessions[cursor]
        assert len(inputs) == len(rows)
        log = [
            dict(tick=t, **{k: v[k] for k in ("scene", "head")})
            for t, v in enumerate(inputs)
        ]
        yield name, i, cursor, rows, log + [journal[-1]]
        cursor += 1
    assert cursor == len(sessions)


def observe(slot, row, side, source):
    name = "cam_" + side + "_wrist"
    assert row["saved"]
    with np.load(slot / ("rgb-%04d.npz" % row["tick"]), allow_pickle=False) as data:
        image = data[name]
    assert sha256(image.tobytes()).hexdigest() == row["images"][name]
    return edge(image, row["state"], side, source)


def predict(slot, rows):
    """Yield a verdict before consuming the observation following the first descent command."""
    bind = None
    for r in rows:
        for e in r["events"]:
            if e["event"] == "transfer":
                turn = e["turn"]
            if e["event"] == "bind":
                assert bind is None
                bind = e
                side = e["side"]
                source = SimpleNamespace(**e["source"])
                lifted = carried = None
        if bind is None:
            continue
        if r["phase"] == "lift" and lifted is None:
            lifted = r["tick"]
            grip = aperture(r["state"], side)
        if r["phase"] == "carry" and carried is None:
            carried = r["tick"]
            start = observe(slot, r, side, source)
            watch = Watch.begin(grip, bind["clamp"], start)
        if r["phase"] == "deposit":
            assert lifted < carried < r["tick"]
            now = observe(slot, r, side, source)
            yield dict(
                turn=turn,
                side=side,
                lift=lifted,
                carry=carried,
                observed=r["tick"],
                before_top=start.top if start else None,
                now_top=now.top if now else None,
                **watch.inspect(now),
            )
            bind = None


def evaluate(cameras, groups):
    rows_out = []
    for group in groups:
        for label, layout, slot, rows, log in load(group):
            evidence = list(predict(cameras / label / f"{slot:03d}", rows))
            for prediction, truth in zip(
                evidence, moves(label, layout, rows, log), strict=True
            ):
                assert (
                    prediction["turn"] == truth["turn"]
                    and prediction["side"] == truth["side"]
                )
                assert (
                    prediction["observed"]
                    == truth["deposit_tick"]
                    < truth["release_tick"]
                )
                rows_out.append(
                    dict(
                        batch=label,
                        layout=layout,
                        segment=slot,
                        **prediction,
                        lead_steps=truth["release_tick"] - prediction["observed"],
                        measured_mm=truth["placed_mm"],
                        large=truth["placed_mm"] > 10,
                    )
                )
    return rows_out


def encode(rows):
    stream = StringIO()
    out = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
    out.writeheader()
    out.writerows(rows)
    return stream.getvalue()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cameras", required=True, type=Path)
    p.add_argument("--report", required=True, type=Path)
    p.add_argument("--write", action="store_true")
    a = p.parse_args()
    cv2.setNumThreads(1)
    if not __debug__:
        raise SystemExit("Use unoptimized Python")
    for label, groups in (("development", DEV), ("interruptions", TRANSFER)):
        rows = evaluate(a.cameras, groups)
        assert len(rows) == (44 if groups == DEV else 12)
        table = encode(rows)
        path = a.report / ("grip-" + label + ".csv")
        if a.write:
            with path.open("x", encoding="utf8") as f:
                f.write(table)
        assert table.encode() == path.read_bytes()
        print(label, len(rows), sha256(table.encode()).hexdigest())
        for field in ("aperture_alert", "visual_alert", "status"):
            print(field, Counter((r["large"], r[field]) for r in rows))
        for r in rows:
            if r["large"] or r["status"] != "steady":
                print(
                    r["batch"],
                    r["layout"],
                    r["turn"],
                    r["opening_error"],
                    r["displacement"],
                    r["width_change"],
                    r["status"],
                    r["measured_mm"],
                )


if __name__ == "__main__":
    main()
