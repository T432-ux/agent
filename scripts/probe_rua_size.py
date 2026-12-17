"""Blind check of isotropic and asymmetric same-colour replacements after occlusion."""

import argparse
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
import lzma
import math
from pathlib import Path
import random

from probe_rua_identity import registration as identity, variations as previous, SAVED
from probe_rua_relook import assess_case, outcome
from probe_rua_vantage import draw, REPORT, ROOT
from rua_runs import line, store
from rua_size.check import LIMIT, screen
from verify_rua_dojo import check_episode, check_result, ARCHIVE, digest, read

if not __debug__:
    raise RuntimeError("Assertions required")

CASES = (("left", -1, 3791601), ("right", 1, 3791602))
COUNT = 240
MODES = (
    "still",
    "moved",
    "turn",
    "missing",
    "two",
    "three",
    "four",
    "six",
    "shifted",
    "asymmetric",
)
DELTA = dict(two=0.002, three=0.003, four=0.004, six=0.006)
REPORT_DIR = REPORT / "size"


def protocol():
    return dict(
        parent=identity(),
        files={
            f: sha256((ROOT / "scripts" / f).read_bytes()).hexdigest()
            for f in (
                "rua_size/check.py",
                "rua_size/controller.py",
                "probe_rua_size.py",
            )
        },
        seeds=list(map(list, CASES)),
        count=COUNT,
        modes=list(MODES),
        change=DELTA,
        limit=LIMIT,
    )


def variation(scene, key, j):
    # Keys control geometry and appearance only. Neither truth nor case type
    # enters screen(), which runs on two ordinary measurements.
    spec, old = previous(scene, key, j)
    w = scene["support"]["width"]
    direction = 1 if random.Random(spec["error"] + 487).getrandbits(1) else -1
    variants = {k: old[k] for k in ("still", "moved", "missing")}
    for k, d in DELTA.items():
        variants[k] = dict(width=w + direction * d, height=w + direction * d)
    variants["shifted"] = old["moved"] | variants["four"]
    variants["asymmetric"] = dict(
        width=w + direction * 0.004, height=w - direction * 0.004
    )
    variants["turn"] = old["moved"] | dict(
        yaw=scene["support"]["yaw"] + direction * math.pi / 8
    )
    return spec, variants


def classify(a, b, history=()):
    if b is None:
        return dict(
            shape="No measurement", width="No measurement", joint="No measurement"
        )
    assert a is not None
    proof = screen(a, b, history)
    prior = proof["prior"]
    reason = prior["reason"]
    width = reason
    if reason is None and prior["width_error"] > LIMIT:
        width = "Width change"
    if reason:
        assert proof["reason"] == reason
    return dict(shape=reason, width=width, joint=proof["reason"])


def evaluate(rows, count=COUNT):
    assert len(rows) == len(CASES) * count
    results = {k: {m: Counter() for m in ("shape", "width", "joint")} for k in MODES}
    by_side = {k: {sign: Counter() for sign in ("plus", "minus")} for k in DELTA}
    for h, (side, sign, key) in enumerate(CASES):
        rng = random.Random(key)
        j = 0
        for row in rows[h * count : (h + 1) * count]:
            assert row["side"] == side and j <= row["draw"] < 50000
            while j <= row["draw"]:
                s = draw(rng, sign)
                j += 1
            spec, variants = variation(s, key, row["draw"])
            assert (
                row["scene"] == s
                and row["photo"] == spec
                and set(row["cases"]) == set(MODES)
            )
            assert 0 <= 10 * row["initial"] <= 9 * row["area"] and row["area"] > 0
            assert row["cases"]["still"]["frames"][0]["pixels"] == row["initial"]
            assert 0 <= row["opening"] <= 0.044 and len(row["prior_image"]) == 64
            for k, value in row["cases"].items():
                mode = (
                    "moved"
                    if k == "turn"
                    else k
                    if k in ("still", "moved", "missing")
                    else "similar"
                )
                truth = s["support"] | (variants[k] or {})
                _, base = assess_case(row, value, mode, truth)
                current = value.get("original", value.get("recovered"))
                assert base == outcome(current, truth, mode)
                votes = classify(row["prior"], current)
                for m, why in votes.items():
                    results[k][m]["refused" if why else base] += 1
                if k in DELTA:
                    group = (
                        "plus" if truth["width"] > s["support"]["width"] else "minus"
                    )
                    by_side[k][group]["refused" if votes["joint"] else base] += 1
    return dict(
        cases=len(rows),
        unavailable=sum(r["prior"] is None for r in rows),
        conditions=results,
        signed=by_side,
    )


def inspect_events(rows):
    history = ()
    for e in (e for row in rows for e in row["events"]):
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
            current = e["measurement"]
            assert abs(math.dist(current["xy"], anchor["xy"]) - e["distance"]) < 1e-8
            assert (
                abs(current["height"] - anchor["height"] - e["vertical_change"]) < 1e-8
            )
            yield dict(
                tick=e["tick"],
                decisions=classify(anchor, current, history),
                proof=screen(anchor, current, history),
            )


def replay():
    study = read(REPORT.parent / "study.json")
    file = REPORT.parent / ARCHIVE
    assert sha256(file.read_bytes()).hexdigest() == study["sha256"]
    dev = []
    with lzma.open(file, "rb") as f:
        for tag in study["batches"]:
            raw = f.readline()
            if tag not in SAVED:
                continue
            name, lock, result, trials, *_ = json.loads(raw)
            assert tag == name and len(trials) == 50
            for i, (rows, score) in enumerate(
                zip(trials, check_result(result), strict=True)
            ):
                check_episode(rows)
                assert score["layout_id"] == i
                dev.append(
                    dict(
                        run=name,
                        layout=i,
                        native=score["success"],
                        protocol=digest(lock),
                        checks=list(inspect_events(rows)),
                    )
                )
        assert not f.read(1)
    assert len({(d["run"], d["layout"]) for d in dev}) == len(dev) == 100
    effects = {}
    for m in ("shape", "width", "joint"):
        denied = [r for r in dev if any(c["decisions"][m] for c in r["checks"])]
        effects[m] = dict(
            changed=len(denied),
            positive=sum(r["native"] for r in denied),
            rejected=sum(
                c["decisions"][m] is not None for r in dev for c in r["checks"]
            ),
        )
    return dict(changes=effects, data=dev, total=sum(len(r["checks"]) for r in dev))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, default=REPORT_DIR)
    parser.add_argument("--root", type=Path)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--lock", action="store_true")
    action.add_argument("--write", action="store_true")
    a = parser.parse_args()
    d = a.report
    path = d / "protocol.json"
    if a.lock:
        d.mkdir(exist_ok=True, parents=True)
        store(
            path, dict(when=datetime.now(timezone.utc).isoformat(), design=protocol())
        )
    plan = read(path)
    assert plan["design"] == protocol()
    if a.lock:
        print(plan["when"], digest(plan))
        return
    saved = replay()
    print(saved["total"], saved["changes"], flush=True)
    fp = d / "screen.json.xz"
    if a.write and not a.root:
        parser.error("Need the local mesh files")
    if a.root:
        from rua_relook_scene import generate

        rows = generate(a.root, variation, CASES, MODES, count=COUNT)
        raw = line(
            dict(
                registration=digest(plan),
                rows=rows,
                summary=evaluate(rows),
                saved=saved,
            )
        )
        if a.write:
            with lzma.open(fp, "xb") as f:
                f.write(raw)
    with lzma.open(fp, "rb") as f:
        payload = f.read()
    data = json.loads(payload)
    if a.root:
        assert raw == payload
    assert data["registration"] == digest(plan) and data["saved"] == saved
    assert data["summary"] == evaluate(data["rows"])
    for k, v in data["summary"]["conditions"].items():
        print(
            k,
            [
                (m, z.get("accurate", 0), z.get("outside", 0), z.get("mismatch", 0))
                for m, z in v.items()
            ],
        )


if __name__ == "__main__":
    main()
