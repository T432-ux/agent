"""Evaluate the geometry of a planned pinch after processing only camera RGB.

One object per image, zero model calls. The analytic test includes rejected
views. It does not simulate finger forces or replace native episode scores.
"""

import argparse
from collections import Counter
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
from time import monotonic_ns

import cv2
import numpy as np

import probe_rua_survey as studio
from rua_dojo.arm import TABLE, TIP, Blocked, rz
from rua_parallax.optics import HEAD
from rua_runs import store
from rua_survey import pinch, selection, stereo, views


def layouts():
    rng = np.random.default_rng(73194)
    for i in range(96):
        xy = tuple(rng.uniform([-0.386, -0.206], [0.386, 0.145]))
        dims = tuple(rng.uniform([0.044, 0.013, 0.011], [0.128, 0.061, 0.084]))
        theta = float(rng.uniform(-np.pi / 2, np.pi / 2))
        colour = tuple(int(c) for c in rng.integers(26, 241, 3))
        yield studio.Scene(
            xy,
            dims,
            theta,
            colour,
            ("fine", "grain", "plain")[i % 3],
            int(rng.integers(1, 1 << 29)),
        )


def plan(camera):
    # This function does not have the scene description or the target mask.
    rgb = camera(HEAD)
    options = selection.regions(rgb)
    part = max(options.values(), key=lambda r: int(r.mask.sum()))
    view = views.plan(studio.origins(), part.target)
    left, right = (views.predict(view.arm, q) for q in view.joints)
    a, b = camera(left), camera(right)
    start = monotonic_ns()
    cloud = stereo.measure(left, right, a, b, view.target)
    candidates, _ = pinch.proposals(cloud, part)
    move = pinch.plan(view.arm, view.joints[-1], candidates)
    return view.arm, move, round((monotonic_ns() - start) / 1e6, 3)


def score(scene, arm, move):
    # Intersect each of three physical contact lines with the reference
    # rectangle. A wide grip along the long axis can legitimately work.
    g = move.approach
    location, hand = arm.fk(g.at(arm, g.low))
    finger = hand[:, 1] @ rz(scene.yaw)
    reach = np.linalg.norm(finger[:2])
    normal = finger[:2] / reach
    axis = int(abs(normal[1]) > abs(normal[0]))
    angle = float(np.degrees(np.arccos(np.clip(abs(normal[axis]), 0, 1))))
    edge = 0.5 * np.asarray(scene.dimensions[:2])
    centre = scene.local(np.array([*g.xy, g.low]))[:2]
    tangent = np.array([-normal[1], normal[0]])
    gap = max(0.0, 0.054 * move.opened - 0.010)
    shut = max(0.0, 0.054 * move.closed - 0.010)
    entry = []
    errors = []
    for d in (-0.006, 0.0, 0.006):
        mid = centre + tangent * d
        t = (np.array([-1, 1]) * edge[axis] - mid[axis]) / normal[axis]
        other = mid[1 - axis] + normal[1 - axis] * t
        if np.max(np.abs(other)) > edge[1 - axis] or min(t) >= 0 or max(t) <= 0:
            errors.append("face")
        entry.extend([-float(min(t)), float(max(t))])
    slack = gap * reach - max(entry)
    overlap = min(entry) - shut * reach
    tip = location[2] + TIP * hand[2, 0] + abs(hand[2, 1]) * max(entry) / reach
    bite = TABLE + scene.dimensions[2] - tip
    if angle > 12:
        errors.append("angle")
    if slack < 0.001:
        errors.append("open")
    if overlap < 0.001:
        errors.append("close")
    if bite < 0.004:
        errors.append("depth")
    return dict(
        ok=not errors,
        errors=sorted(set(errors)),
        normal_error_deg=round(angle, 3),
        center_error_mm=round(float(np.linalg.norm(centre)) * 1000, 3),
        width_bias_mm=round((move.pose.width - entry[2] - entry[3]) * 1000, 3),
        opening_margin_mm=round(float(slack * 1000), 3),
        closing_margin_mm=round(float(overlap * 1000), 3),
        overlap_mm=round(float(bite * 1000), 3),
    )


def evaluate(scene):
    field = studio.texture(scene.seed)
    frames = []

    def camera(c):
        rgb, _ = studio.render(c, scene, field, scene.seed + len(frames) + 1)
        frames.append(sha256(rgb).hexdigest())
        return rgb

    data = dict(scene=asdict(scene), frames=frames)
    try:
        arm, move, time = plan(camera)
    except Blocked as e:
        return dict(**data, stop=str(e), ok=False)
    return dict(
        **data,
        arm=arm.side,
        move=asdict(move),
        elapsed_ms=time,
        **score(scene, arm, move),
    )


def summary(rows):
    ready = [r for r in rows if "move" in r]
    errors = Counter(label for r in ready for label in r["errors"])
    stops = Counter(r["stop"] for r in rows if "stop" in r)
    out = dict(
        n=len(rows),
        planned=len(ready),
        ok=sum(r["ok"] for r in rows),
        stops=dict(stops),
        errors=dict(errors),
    )
    if ready:
        for k in ("normal_error_deg", "width_bias_mm", "center_error_mm", "elapsed_ms"):
            out[k] = [
                round(float(z), 3)
                for z in np.percentile([r[k] for r in ready], [10, 50, 90])
            ]
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--verify", action="store_true")
    a = p.parse_args()
    cv2.setNumThreads(1)
    rows = []
    saved = json.loads(a.out.read_bytes()) if a.verify else None
    for i, scene in enumerate(layouts()):
        r = evaluate(scene)
        if a.verify and "move" in r:
            duration = saved["rows"][i]["elapsed_ms"]
            assert 0 < duration < 10000
            r["elapsed_ms"] = duration
        rows.append(r)
        if (i + 1) % 12 == 0:
            print(i + 1, sum(v["ok"] for v in rows), flush=True)
    files = [
        Path(__file__),
        Path(studio.__file__),
        *(Path(m.__file__) for m in (selection, pinch, views, stereo)),
    ]
    data = dict(
        sources={f.name: sha256(f.read_bytes()).hexdigest() for f in files},
        summary={
            k: summary([r for r in rows if r["scene"]["mode"] == k])
            for k in ("fine", "grain", "plain")
        },
        overall=summary(rows),
        rows=rows,
    )
    if a.verify:
        assert json.loads(json.dumps(data, allow_nan=False)) == saved
    else:
        store(a.out, data)
    print(data["overall"])


if __name__ == "__main__":
    main()
