"""Supplementary RGB identity test. No extra acceptance or simulated success."""

import argparse
from collections import Counter
from hashlib import sha256
import json
import lzma
import math
from pathlib import Path
import random
import re

from probe_rua_relook import (
    assess_case,
    outcome,
    protocol as baseline,
    variation as original,
)
from probe_rua_vantage import draw, REPORT, ROOT
from rua_identity.shape import check
from rua_runs import line
from verify_rua_dojo import check_episode, check_result, ARCHIVE, digest, read

if not __debug__:
    raise RuntimeError("Keep assertions enabled")

CASES = (("left", -1, 783421), ("right", 1, 783422))
COUNT = 120
MODES = ("still", "moved", "missing", "similar", "width", "height", "close")
SAVED = ("feedback27-one-c18-v2-joined", "feedback27-two-c18-v2")


def registration():
    files = [
        "probe_rua_identity.py",
        "rua_identity/shape.py",
        "rua_identity/controller.py",
    ]
    return dict(
        optical_base=baseline()["sources"],
        geometry=baseline()["geometry"],
        sources={
            k: sha256((ROOT / "scripts" / k).read_bytes()).hexdigest() for k in files
        },
        seeds=[list(r) for r in CASES],
        each=COUNT,
        conditions=list(MODES),
    )


def variations(scene, key, j):
    spec, v = original(scene, key, j)
    x, y = scene["support"]["xy"]
    w = scene["support"]["width"]
    rng = random.Random(spec["error"] + 726)
    d = rng.uniform(0.012, 0.024)
    a = rng.uniform(0, math.pi / 2)
    v["moved"] = dict(
        xy=[
            x - math.copysign(d * math.cos(a), x),
            y - math.copysign(d * math.sin(a), y),
        ]
    )
    sign = 1 if w <= 0.040 else -1
    v.update(
        width=dict(width=w + sign * 0.009),
        height=dict(height=w + sign * 0.011),
        close=dict(width=w + sign * 0.004, height=w + sign * 0.004),
    )
    return spec, v


def decisions(prior, measurement, history=()):
    if measurement is None:
        return "No measurement", "No measurement"
    a, b = prior, measurement
    original = (
        abs(a["width"] - b["width"]) > 0.006
        or abs(a["height"] - b["height"]) > 0.007
        or b["residual"] > 1.1
        or math.dist(a["xy"], b["xy"]) > 0.007
    )
    return (
        "Repeat initial screen" if original else None,
        check(a, b, history)["reason"],
    )


def evaluate(rows, count=COUNT):
    assert len(rows) == len(CASES) * count
    counts = {k: {c: Counter() for c in ("original", "repeat", "shape")} for k in MODES}
    reasons = {k: Counter() for k in MODES}
    for i, (side, sign, key) in enumerate(CASES):
        rng = random.Random(key)
        cursor = 0
        for r in rows[i * count : (i + 1) * count]:
            assert r["side"] == side and cursor <= r["draw"] < 50000
            while cursor <= r["draw"]:
                s = draw(rng, sign)
                cursor += 1
            spec, v = variations(s, key, r["draw"])
            assert (
                s == r["scene"] and r["photo"] == spec and set(r["cases"]) == set(MODES)
            )
            assert 0 <= 10 * r["initial"] <= 9 * r["area"] and r["area"] > 0
            assert 0 <= r["opening"] <= 0.044 and re.fullmatch(
                r"[0-9a-f]{64}", r["prior_image"]
            )
            for condition, c in r["cases"].items():
                m = (
                    condition
                    if condition in ("still", "moved", "missing")
                    else "similar"
                )
                truth = s["support"] | (v[condition] or {})
                _, base = assess_case(r, c, m, truth)
                val = c.get("original", c.get("recovered"))
                assert outcome(val, truth, m) == base
                again, why = decisions(r["prior"], val)
                if val is not None and why:
                    reasons[condition][why] += 1
                for label, block in (
                    ("original", None),
                    ("repeat", again),
                    ("shape", why),
                ):
                    counts[condition][label]["refused" if block else base] += 1
    return dict(
        n=len(rows),
        no_prior=sum(r["prior"] is None for r in rows),
        conditions=counts,
        reasons=reasons,
    )


def trace(events):
    """Use the latest reading for movement and only this object's shape history."""
    history = ()
    anchor = None
    for e in events:
        k = e["event"]
        if k == "initial":
            items = e["surfaces"]
        elif k == "program":
            anchor = items[e["order"][0]]
        elif k == "bind":
            source = e["source"]
        elif k == "handoff":
            anchor = e["support"]
        elif k == "placement":
            anchor = e["measurement"]
            history = (source, anchor)
        elif k == "recheck":
            now = e["measurement"]
            assert abs(now["height"] - anchor["height"] - e["vertical_change"]) < 1e-8
            assert abs(math.dist(now["xy"], anchor["xy"]) - e["distance"]) < 1e-8
            again, shape = decisions(anchor, now, history)
            yield dict(
                tick=e["tick"],
                repeat=again,
                shape=shape,
                proof=check(anchor, now, history),
            )


def archive():
    study = read(REPORT.parent / "study.json")
    file = REPORT.parent / ARCHIVE
    assert study["sha256"] == sha256(file.read_bytes()).hexdigest()
    out = []
    with lzma.open(file, "rb") as stream:
        for name in study["batches"]:
            raw = stream.readline()
            if name not in SAVED:
                continue
            tag, lock, result, trials, *_ = json.loads(raw)
            assert tag == name and len(trials) == 50
            scores = check_result(result)
            for i, (rows, score) in enumerate(zip(trials, scores, strict=True)):
                assert score["layout_id"] == i
                check_episode(rows)
                checks = list(trace(e for r in rows for e in r["events"]))
                out.append(
                    dict(
                        name=name,
                        protocol=digest(lock["protocol"]),
                        layout=i,
                        native=score["success"],
                        checks=checks,
                    )
                )
    assert len(out) == 100 and len({(o["name"], o["layout"]) for o in out}) == 100
    return dict(
        rows=out,
        summary=dict(
            n=len(out),
            native=sum(o["native"] for o in out),
            checks=sum(len(o["checks"]) for o in out),
            **{
                kind: dict(
                    rejected=sum(o[kind] is not None for r in out for o in r["checks"]),
                    changed=sum(any(c[kind] for c in r["checks"]) for r in out),
                    changed_native=sum(
                        r["native"] and any(c[kind] for c in r["checks"]) for r in out
                    ),
                )
                for kind in ("repeat", "shape")
            },
        ),
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path)
    ap.add_argument("--output", type=Path, default=REPORT / "identity.json.xz")
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()
    if a.write and not a.root:
        ap.error("Supply the local X5 asset root")
    identity = registration()
    saved = archive()
    print(saved["summary"], flush=True)
    if a.root:
        from rua_relook_scene import generate

        obs = generate(a.root, variations, CASES, MODES, count=COUNT)
        data = line(
            dict(protocol=identity, rows=obs, results=evaluate(obs), saved=saved)
        )
        if a.write:
            with lzma.open(a.output, "xb") as f:
                f.write(data)
    with lzma.open(a.output, "rb") as f:
        raw = f.read()
    report = json.loads(raw)
    assert report["protocol"] == identity and report["saved"] == saved
    assert report["results"] == evaluate(report["rows"])
    if a.root:
        assert data == raw
    for k, part in report["results"]["conditions"].items():
        print(k, part)


if __name__ == "__main__":
    main()
