"""Post-hoc X5 wrist diagnostics for interrupted readbacks. No action interface."""

import argparse
from hashlib import sha256
from math import dist
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np

from probe_rua_precontact import picture, pixels
from report_rua_clarified import LABEL
from report_rua_stage6 import ledger
from rua_appearance.exposure import compare, features
from rua_dojo.arm import PAD, sensors
from rua_inhand.monitor import read
from rua_parallax.optics import wrist
from verify_rua_stage6 import REPORT, load


def rays(rgb, state, side, item):
    """Recover the 21 colour runs before the existing edge estimator's spread veto."""
    _, pos, basis = sensors(state, side)
    cam = wrist(state, side)
    centre = pos + PAD * basis[:, 0]
    x, y = map(round, cam.project(centre))
    size = item.width * cam.focal / float((centre - cam.eye) @ cam.basis[:, 2])
    columns = np.rint(np.linspace(x - 0.16 * size, x + 0.16 * size, 21)).astype(int)
    top = max(0, y - round(1.1 * size))
    hue, sat, val = cv2.split(cv2.cvtColor(rgb[top : y + 1], cv2.COLOR_RGB2HSV))
    gap = np.abs(hue.astype(np.float32) - item.hue)
    color = np.asarray(item.color, float)
    threshold = max(68, 0.55 * 255 * np.ptp(color) / color.max())
    visible = (np.minimum(gap, 180 - gap) < 8) & (sat > threshold) & (val > 40)
    mask = cv2.morphologyEx(
        visible.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8)
    )
    blank = mask[::-1, columns] == 0
    heights = blank.argmax(axis=0)
    keep = heights[(heights > size * 0.16) & blank.any(axis=0)]
    spread = float(np.ptp(np.percentile(keep, (20, 80)))) if len(keep) else None
    return dict(
        heights="|".join(str(h) for h in heights),
        supported=len(keep),
        spread=spread,
        limit=round(0.095 * size, 4),
        passes_height=int(len(keep) >= 14 and spread <= 0.095 * size),
    )


def image(local, i, r, side, write):
    key = f"boundary-{i:02d}-{r['tick']:03d}"
    path = REPORT / "views" / (key + ".png")
    cam = "cam_" + side + "_wrist"
    if local:
        raw = pixels(local, LABEL, i, r, cam)
        if write and not path.exists():
            ok, buf = cv2.imencode(".png", raw[:, :, ::-1])
            assert ok
            with path.open("xb") as f:
                f.write(buf.tobytes())
    rgb = picture(key)
    assert r["saved"] and sha256(rgb.tobytes()).hexdigest() == r["images"][cam]
    return rgb


def observations(local, write):
    data, results = load(LABEL)
    for result in results:
        i = result["layout"]
        rows, log = data["policy"][i], data["client"][i]
        events = [e for r in rows for e in r["events"]]
        if any(e["event"] == "amendment" for e in events):
            continue
        brakes = [e for e in events if e["event"] == "brake"]
        if not brakes:
            continue
        (brake,) = brakes
        side = brake["side"]
        bind = [e for e in events if e["event"] == "bind"][-1]
        assert side == bind["side"] and not result["passed"]
        item = SimpleNamespace(**bind["source"])
        held = [e for e in events if e["event"] == "grip"]
        closed = [e["tick"] for e in held if e["stage"] == "closed"][-1]
        stages = {e["tick"]: e for e in held if e["tick"] >= closed}
        tick = brake["tick"] - 1
        assert any(e["event"] == "in_transit" for e in rows[tick]["events"])
        # Ground truth is confined to this offline audit. Choose the airborne item.
        (obj,) = [
            k
            for k, p in enumerate(log[tick]["scene"]["objects"])
            if p[2] - log[0]["scene"]["objects"][k][2] > 0.030
        ]
        for t in sorted({*stages, tick}):
            row = rows[t]
            event = stages.get(t)
            state = row["state"]
            rgb = image(local, i, row, side, write)
            reading = read(rgb, state, side, item, bind["clamp"])
            if event:
                assert reading.dump() == event["reading"] and event["side"] == side
            obj_pos = np.array(log[t]["scene"]["objects"][obj])
            _, pos, frame = sensors(state, side)
            relative = frame.T @ (obj_pos - pos)
            if t == closed:
                anchor, origin = features(rgb), relative
            run = rays(rgb, state, side, item)
            if reading.outline is not None:
                assert (
                    run["passes_height"] and reading.outline.support == run["supported"]
                )
            score = compare(anchor, features(rgb))
            yield dict(
                layout=i,
                tick=t,
                side=side,
                stage=event["stage"] if event else "in_transit",
                online_grip=event["status"] if event else None,
                online_appearance=int(
                    any(e["event"] == "appearance" for e in row["events"])
                ),
                outline=int(reading.outline is not None),
                width_error=reading.width_error,
                wrist_since_closure_mm=round(dist(origin, relative) * 1000, 4),
                **run,
                **score,
            )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cameras", type=Path)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    if args.write and not args.cameras:
        parser.error("Writing requires original RGB")
    ledger("boundaries.csv", list(observations(args.cameras, args.write)), args.write)
