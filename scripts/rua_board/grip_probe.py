"""A separate MuJoCo hold probe, never imported by the controller.

See docs/agent-rua/workbench/GRIP_PLAN.md for the design and limitations.
The scene is synthetic. Only the scoring functions use object ground truth.
"""

from __future__ import annotations

import argparse
import csv
import time
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

import cv2
import mujoco as mj
import numpy as np
from practice import DEMO, HOME, Skill, World, choose, measure
from world import HZ, PALETTE

CASES = {
    "steady": None,
    "dim": None,
    "background": None,
    "slip": 0.023,
    "drop": 0.010,
    "mixed": 0.023,
}
POSES = (-0.18, 0.18)
CENTER = (-0.09, -0.071)
INTERVALS = 6


def fixture(item, yaw):
    primary = replace(item, xy=CENTER, yaw=yaw)
    other = replace(DEMO.pieces[2], xy=(0.21, -0.08), color="red", yaw=0.0)
    return replace(DEMO, pieces=(primary, other))


def ground_truth(w):
    # mj_step advances qpos. Recompute forward kinematics before reading the
    # same instant's camera and body transforms.
    mj.mj_forward(w.model, w.data)
    hand = w.data.body("hand")
    item = w.data.body("part0")
    inv = hand.xmat.reshape(3, 3).T
    return inv @ (item.xpos - hand.xpos), inv @ item.xmat.reshape(3, 3)


def observed_region(rgb, hue):
    # Same hue and saturation convention as the local overhead observer.
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV).astype(float)
    difference = np.abs(hsv[:, :, 0] - hue)
    valid = (
        (np.minimum(difference, 180 - difference) < 6)
        & (hsv[:, :, 1] > 105)
        & (hsv[:, :, 2] > 55)
    )
    count, labels, stats, _ = cv2.connectedComponentsWithStats(valid.astype(np.uint8))
    if count < 2:
        return np.zeros_like(valid)
    return labels == (1 + stats[1:, cv2.CC_STAT_AREA].argmax())


def image_signals(before, now, mask, other):
    intersection = int((mask & other).sum())
    union = int((mask | other).sum())
    d = float(np.abs(before[mask].astype(float) - now[mask]).mean())
    center = None
    if other.any():
        center = float(
            np.linalg.norm(
                np.argwhere(mask).mean(axis=0) - np.argwhere(other).mean(axis=0)
            )
        )
    return {
        "mask_iou": round(intersection / union, 5),
        "center_px": round(center, 3) if center is not None else "",
        "rgb_mae": round(d, 3),
    }


def disturb(w, case, item, angle):
    if case == "dim":
        w.model.vis.headlight.diffuse[:] *= 0.48
        w.model.vis.headlight.ambient[:] *= 0.48
        w.model.light_diffuse[:] *= 0.48
    if case in ("background", "mixed"):
        # Only the second, ungrasped piece is moved. Its color now matches
        # the held one. Both surfaces are rendered by the physics engine.
        color = PALETTE[item.color]
        other = w.model.body("part1").id
        w.model.geom_rgba[w.model.geom_bodyid == other, :3] = color
        rot = np.array(
            [[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]]
        )
        xy = np.array(CENTER) + rot @ np.array([0.037, 0.084])
        w.intervention(1, xy)
    if CASES[case] is not None:
        for finger in ("left", "right"):
            joint = w.model.body(finger).id
            w.model.geom_friction[w.model.geom_bodyid == joint, 0] = CASES[case]


def trial(item, yaw, case, images):
    with World(fixture(item, yaw)) as w:
        frame = measure(w.clock, time.monotonic_ns(), w.view())
        pick = choose(frame, item.color, "piece")
        target = frame.regions[pick]
        tray = choose(frame, "purple", "tray")
        skill = Skill(frame, pick, tray, np.array(HOME))
        while skill.phase != "carry":
            w.step(skill.advance(w.read()))
        for _ in range(10):
            w.step(skill.goal)
        zero, rotation = ground_truth(w)
        previous = w.view("wrist", False)
        initial = observed_region(previous, target.hue)
        if not initial.any() or np.linalg.norm(zero) > 0.012:
            raise ValueError("No stable baseline")
        signature = sha256(previous.tobytes() + w.data.qpos.tobytes()).hexdigest()
        gap = 2000 * (w.read()[-1] - 0.006)
        strip = []
        for i in range(INTERVALS + 1):
            if i == 1:
                disturb(w, case, item, float(w.read()[5]))
            if i:
                w.step(skill.goal)
            pos, rot = ground_truth(w)
            delta = (pos - zero) * 1000
            angle = float(
                np.degrees(
                    np.arccos(np.clip((np.trace(rot @ rotation.T) - 1) / 2, -1, 1))
                )
            )
            measured = w.read()
            actual = 2000 * (measured[-1] - 0.006)
            now = w.view("wrist", False)
            region = observed_region(now, target.hue)
            strip.append(cv2.cvtColor(now, cv2.COLOR_RGB2BGR))
            yield {
                "item": item.color,
                "yaw_rad": yaw,
                "condition": case,
                "step": i,
                "ms": int(1000 * i / HZ),
                "gap_mm": round(actual, 5),
                "gap_delta_mm": round(actual - gap, 5),
                "down_mm": round(float(-delta[2]), 5),
                "translation_mm": round(float(np.linalg.norm(delta)), 5),
                "rotation_deg": round(angle, 5),
                "gap_guard": int(measured[-1] < 0.014),
                "down_4mm": int(-delta[2] >= 4),
                **image_signals(previous, now, initial, region),
                "start_sha256": signature,
            }
        name = f"{item.color}-{POSES.index(yaw)}-{case}.jpg"
        if not cv2.imwrite(
            str(images / name), np.hstack(strip), [cv2.IMWRITE_JPEG_QUALITY, 93]
        ):
            raise RuntimeError(name)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "--out",
        type=Path,
        required=True,
        help="A new folder for the ledger and wrist images",
    )
    args = cli.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    images = args.out / "wrist"
    images.mkdir()
    data = []
    for piece in DEMO.pieces:
        for yaw in POSES:
            signatures = set()
            for case in CASES:
                records = list(trial(piece, yaw, case, images))
                signatures.add(records[0]["start_sha256"])
                data.extend(records)
                at4 = next((r["ms"] for r in records if r["down_4mm"]), None)
                stop = next((r["ms"] for r in records if r["gap_guard"]), None)
                print(piece.color, yaw, case, "down>=4mm", at4, "gap", stop, flush=True)
            if len(signatures) != 1:
                raise RuntimeError("Initial frames differ")
    with (args.out / "measurements.csv").open("x", encoding="utf8", newline="") as f:
        writer = csv.DictWriter(f, list(data[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(data)
    print(mj.__version__, len(data), "observations")


if __name__ == "__main__":
    main()
