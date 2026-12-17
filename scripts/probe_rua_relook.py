"""Audit RGB remeasurement after an occlusion. This is not a physics score."""

import argparse
from collections import Counter
from hashlib import sha256
import json
import lzma
import math
from pathlib import Path
import random
import re

from probe_rua_vantage import draw, registration as mesh, REPORT, ROOT
from rua_runs import line

if not __debug__:
    raise RuntimeError("Keep assertions enabled")

CASES = (("left", -1, 472771), ("right", 1, 472772))
COUNT = 120
MODES = ("still", "moved", "missing", "similar")
MAX_XY = 0.005
MAX_Z = 0.006


def protocol():
    files = [
        "probe_rua_relook.py",
        "rua_relook_scene.py",
        "rua_dojo_follow/agent.py",
        "rua_dojo_follow/photometry.py",
        "rua_vantage/controller.py",
        "probe_rua_vantage.py",
    ]
    prev = mesh()
    return dict(
        sources=prev["sources"]
        | {p: sha256((ROOT / "scripts" / p).read_bytes()).hexdigest() for p in files},
        geometry=prev["geometry"],
        cases=[list(v) for v in CASES],
        each=COUNT,
        modes=list(MODES),
        max_xy=MAX_XY,
        max_z=MAX_Z,
        movement=0.016,
        replacement_delta=0.012,
        goal_jitter=0.006,
    )


def variation(values, key, j):
    seed = (key << 20) + j
    rng = random.Random(seed)
    spec = dict(
        hue=rng.randrange(180), look=rng.getrandbits(48), error=rng.getrandbits(48)
    )
    part = values["support"]
    x, y = part["xy"]
    w = part["width"]
    other = w + (0.012 if w <= 0.040 else -0.012)
    return spec, dict(
        still={},
        moved=dict(xy=[x, y - math.copysign(0.016, y)]),
        missing=None,
        similar=dict(width=other, height=other),
    )


def outcome(value, truth, mode):
    if value is None:
        return "refused"
    assert 0 < value["pixels"] and all(
        math.isfinite(v)
        for v in [*value["xy"], value["height"], value["width"], value["residual"]]
    )
    if mode in ("missing", "similar"):
        return "mismatch"
    return (
        "accurate"
        if math.dist(value["xy"], truth["xy"]) <= MAX_XY
        and abs(value["height"] - truth["width"]) <= MAX_Z
        else "outside"
    )


def assess_case(row, rec, mode, truth):
    frames = rec["frames"]
    path = [f["step"] for f in frames]
    assert path in (
        ["lift"],
        ["lift", "seek"],
        ["lift", "retry"],
        ["lift", "seek", "retry"],
    )
    assert frames[0]["goal"] == row["q"] and frames[0]["actual"] == row["q"]
    if mode == "still":
        assert (
            frames[0]["pixels"] == row["initial"] and frames[0]["area"] == row["area"]
        )
    last = None
    for f in frames:
        assert re.fullmatch(r"[0-9a-f]{64}", f["image"])
        assert 0 <= f["pixels"] <= f["area"] and (f["area"] == 0) == (mode == "missing")
        assert len(f["actual"]) == len(f["goal"]) == 6
        assert (
            max(abs(x - y) for x, y in zip(f["actual"], f["goal"], strict=True))
            <= 0.006000001
        )
        if last is not None:
            assert (
                max(abs(x - y) for x, y in zip(last, f["goal"], strict=True))
                <= 0.870001
            )
        last = f["actual"]
    raw = {k: v for k, v in rec.items() if k != "frames"}
    if row["prior"] is None:
        assert raw == {"no_prior": True} and len(path) == 1
    elif "original" in raw:
        assert set(raw) == {"original"} and "retry" not in path and raw["original"]
    else:
        assert set(raw) in ({"refused", "recovered"}, {"refused", "stop"})
        assert raw["refused"] and (
            "stop" in raw or (raw["recovered"] and "retry" in path)
        )
    old = outcome(raw.get("original"), truth, mode)
    new = outcome(raw.get("original", raw.get("recovered")), truth, mode)
    assert old == "refused" or old == new
    return old, new


def evaluate(rows, count=COUNT):
    assert len(rows) == count * len(CASES)
    tally = {mode: Counter() for mode in MODES}
    for i, (side, sign, key) in enumerate(CASES):
        cursor = 0
        rng = random.Random(key)
        for r in rows[i * count : (i + 1) * count]:
            assert r["side"] == side and cursor <= r["draw"] < 50000
            while cursor <= r["draw"]:
                scene = draw(rng, sign)
                cursor += 1
            assert scene == r["scene"]
            spec, variants = variation(scene, key, r["draw"])
            assert r["photo"] == spec and set(r["cases"]) == set(MODES)
            assert r["area"] > 0 and 0 <= 10 * r["initial"] <= 9 * r["area"]
            assert 0 <= r["opening"] <= 0.044 and re.fullmatch(
                r"[0-9a-f]{64}", r["prior_image"]
            )
            for m, rec in r["cases"].items():
                cfg = scene["support"] | (variants[m] or {})
                a, b = assess_case(r, rec, m, cfg)
                v = tally[m]
                v["n"] += 1
                v["old_" + a] += 1
                v["final_" + b] += 1
                v["retry_view"] += int(rec["frames"][-1]["step"] == "retry")
                v["seek"] += int(any(p["step"] == "seek" for p in rec["frames"]))
                if a != b:
                    v["added_" + b] += 1
    return dict(
        n=len(rows),
        no_prior=sum(r["prior"] is None for r in rows),
        cases={m: dict(c) for m, c in tally.items()},
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path)
    ap.add_argument("--output", type=Path, default=REPORT / "relook.json.xz")
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()
    if a.write and not a.root:
        ap.error("Provide the official X5 mesh directory for generation")
    identity = protocol()
    if a.root:
        from rua_relook_scene import generate

        observations = generate(a.root, variation, CASES, MODES, count=COUNT)
        payload = line(
            dict(protocol=identity, rows=observations, results=evaluate(observations))
        )
        if a.write:
            with lzma.open(a.output, "xb") as target:
                target.write(payload)
    with lzma.open(a.output, "rb") as f:
        raw = f.read()
    report = json.loads(raw)
    assert report["protocol"] == identity and report["results"] == evaluate(
        report["rows"]
    )
    if a.root:
        assert payload == raw
    print(report["results"])


if __name__ == "__main__":
    main()
