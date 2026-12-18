"""Apply the closed-jaw check before any lift. Keep physical labels out of the predictor."""

import argparse
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from collections import Counter
from statistics import median

import cv2
import numpy as np

from probe_rua_inhand import DEV, TRANSFER, load, moves, encode
from rua_inhand.monitor import read, compare


def observe(slot, r, bind):
    name = "cam_" + bind["side"] + "_wrist"
    with np.load(slot / ("rgb-%04d.npz" % r["tick"]), allow_pickle=False) as f:
        rgb = f[name]
    assert r["saved"] and sha256(rgb.tobytes()).hexdigest() == r["images"][name]
    return read(
        rgb, r["state"], bind["side"], SimpleNamespace(**bind["source"]), bind["clamp"]
    )


def predict(slot, rows):
    active = None
    for r in rows:
        for e in r["events"]:
            if e["event"] == "transfer":
                turn = e["turn"]
            if e["event"] == "bind":
                assert active is None
                active = e
                closed = lifted = None
        if active is None:
            continue
        if r["phase"] == "lift" and closed is None:
            t = r["tick"]
            closed = observe(slot, r, active)
        if r["phase"] == "carry" and lifted is None:
            lifted = observe(slot, r, active)
        if r["phase"] == "deposit":
            carried = observe(slot, r, active)
            yield dict(
                turn=turn,
                side=active["side"],
                lift=t,
                opening_error=closed.width_error,
                slope=closed.slope,
                before_lift=closed.alert,
                after_lift=compare(closed, lifted),
                after_carry=compare(lifted, carried),
            )
            active = None


def run(cameras, report, write):
    cv2.setNumThreads(1)
    for label, group in (("development", DEV), ("interruptions", TRANSFER)):
        results = []
        for kind in group:
            for batch, index, segment, rows, log in load(kind):
                records = list(predict(cameras / batch / f"{segment:03d}", rows))
                for check, truth in zip(
                    records, moves(batch, index, rows, log), strict=True
                ):
                    assert (
                        check["turn"] == truth["turn"]
                        and check["side"] == truth["side"]
                        and check["lift"] == truth["lift_tick"]
                    )
                    results.append(
                        dict(
                            batch=batch,
                            layout=index,
                            segment=segment,
                            **check,
                            lead_steps=truth["release_tick"] - check["lift"],
                            measured_mm=truth["placed_mm"],
                            large=truth["placed_mm"] > 10,
                        )
                    )
        assert len(results) == (44 if label == "development" else 12)
        output = encode(results)
        path = report / f"lift-{label}.csv"
        if write:
            with path.open("x", encoding="utf8") as f:
                f.write(output)
        assert path.read_bytes() == output.encode()
        print(label, sha256(output.encode()).hexdigest())
        for field in ("before_lift", "after_lift", "after_carry"):
            print(field, Counter((r["large"], r[field]) for r in results))
        print("Median steps to release", median(r["lead_steps"] for r in results))
        for r in results:
            if r["before_lift"] or r["large"] or r["slope"] is None:
                print(
                    r["batch"],
                    r["layout"],
                    r["turn"],
                    r["slope"],
                    r["opening_error"],
                    r["measured_mm"],
                    r["lead_steps"],
                )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cameras", required=True, type=Path)
    p.add_argument("--report", required=True, type=Path)
    p.add_argument("--write", action="store_true")
    args = p.parse_args()
    if not __debug__:
        raise SystemExit("Use unoptimized Python")
    run(args.cameras, args.report, args.write)
