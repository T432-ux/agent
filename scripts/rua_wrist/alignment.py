"""Development-only lag diagnostic. Reports correlations without modifying the camera data."""

import argparse
import json
from pathlib import Path

import cv2
import h5py
import numpy as np

from motion import estimate
from windows import select


def response(root, registration):
    index = registration["index"]
    if index["split"] != "dev":
        raise ValueError(
            "Estimate the plausible offset range only on development recordings"
        )
    for row in select(root, index):
        with h5py.File(root / row["path"], "r") as h:
            for side, xs in row["states"].items():
                rate = np.diff(xs)
                previous = None
                shifts = []
                for raw in h[f"vision/cam_{side}_wrist/colors"]:
                    frame = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
                    gray = cv2.GaussianBlur(
                        cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (5, 5), 1.2
                    )
                    # Early edge estimate. Preserve the pilot calculation
                    # separately from the pad-intensity method under test.
                    now = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)[325:455].clip(
                        -90, 90
                    )
                    if previous is not None:
                        p = estimate(previous, now)
                        ok = (
                            min(p["confidence"]) > 0.3
                            and abs(p["left"] + p["right"]) <= 8
                        )
                        shifts.append(p["right"] - p["left"] if ok else 0)
                    previous = now
                observed = np.array(shifts).clip(-23, 23)[20:-20]
                scores = {
                    str(k): round(
                        float(np.corrcoef(observed, rate[20 - k : -20 - k])[0, 1]), 3
                    )
                    for k in range(-15, 16)
                }
                yield dict(
                    task=row["task"],
                    side=side,
                    robot=row["robot"],
                    corr=scores,
                    shift=shifts,
                )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data", type=Path, required=True)
    p.add_argument("--protocol", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    cv2.setNumThreads(1)
    out = list(response(a.data, json.loads(a.protocol.read_bytes())))
    with a.out.open("x") as f:
        json.dump(out, f, indent=2, allow_nan=False)
        f.write("\n")
    for row in out:
        c = row["corr"]
        print(row["task"], row["side"], max(c, key=c.get), max(c.values()), c["0"])


if __name__ == "__main__":
    main()
