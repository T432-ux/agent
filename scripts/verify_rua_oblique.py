"""Check active RGB registration and the physically executed commands."""

import argparse
from collections import Counter
import json
import lzma
import math
from pathlib import Path
import re

from verify_rua_slide import (
    HOME,
    LO,
    HI,
    SPEED,
    ARCHIVE,
    ROOT,
    check_restart,
    physical,
    pack,
    angle,
    digest,
    fingerprint,
    read,
    stats,
    store,
)
from verify_rua_moving import check_stroke

if not __debug__:
    raise RuntimeError("Checks cannot be disabled")

REPORT = ROOT / "docs/agent-rua/slide/oblique"
PARK = [0.30, *HOME[1:]]


def at(r, t):
    return (r["initial"] if not t else r["rows"][t - 1])["object"]


def location(case, record, exposure):
    if "error" in exposure:
        assert exposure["error"] and "plan" not in exposure
        return None
    t = exposure["tick"]
    obj = at(record, t)
    yaw = angle(case["goal"][2] - obj[3])
    projected = exposure["flat"]
    xy = exposure["center"]
    assert 0.007 <= exposure["height"] <= 0.082 and exposure["fit_ms"] > 0
    assert (
        0.77 <= exposure["agreement"] <= 1
        and exposure["agreement"] - exposure["alternative"] >= 0.017
    )
    return dict(
        tick=t,
        position_mm=1000 * math.dist(xy, obj[:2]),
        flat_error_mm=1000 * math.dist(projected, obj[:2]),
        pad_error_mm=1000 * math.dist(exposure["pad"], case["goal"][:2]),
        gap_mm=1000
        * math.dist(
            [a - b for a, b in zip(exposure["pad"], xy, strict=True)],
            [a - b for a, b in zip(case["goal"][:2], obj[:2], strict=True)],
        ),
        turn_deg=math.degrees(abs(angle(exposure["turn"] - yaw))),
        height_mm=1000 * abs(exposure["height"] - case["height"]),
        fit_ms=exposure["fit_ms"],
    )


def score(case, r):
    rows = r["rows"]
    observations = r["result"]["exposures"]
    assert 6 <= len(rows) == r["result"]["steps"] <= 600
    assert 2 <= len(observations) <= 7 and observations[0]["tick"] == 0
    assert r["result"]["status"] in ("aligned", "budget", "uncertain")
    assert math.dist(at(r, 0)[:2], case["start"][:2]) < 0.001
    assert abs(angle(at(r, 0)[3] - case["start"][2])) < 0.01
    v = r["initial"]["hand"]
    assert math.dist(v, HOME) < 0.001
    for row in rows:
        for p, q, lo, hi, rate in zip(v, row["action"], LO, HI, SPEED, strict=True):
            assert lo <= q <= hi and abs(q - p) <= rate + 1e-12
        v = row["action"]
        assert all(math.isfinite(x) for x in row["hand"] + row["object"])
        assert row["bottom"] <= row["object"][2] <= row["top"]
    end = 0
    observed = []
    estimates = []
    for j, e in enumerate(observations):
        assert re.fullmatch("[0-9a-f]{64}", e["photo"])
        observed.append(location(case, r, e))
        if j == 0:
            assert "plan" not in e
            continue
        t = e["tick"]
        assert end < t < len(rows)
        assert all(a["phase"] == "park" for a in rows[end:t])
        assert all(a["action"] == PARK for a in rows[t - 3 : t])
        assert math.dist(rows[t - 1]["hand"], PARK) < 0.003
        if observed[-1] is not None:
            assert e["pad"] == observations[1]["pad"]
            assert e["height"] == observations[1]["height"]
        if "plan" not in e:
            assert j == len(observations) - 1
            end = t
            break
        assert j <= 5 and e["estimate"]["simulation_ms"] > 0
        estimates.append(e["estimate"]["simulation_ms"])
        start = t
        while rows[start]["phase"] == "hover":
            start += 1
        assert start > t
        # The paired online study finishes each stroke by moving to the middle.
        # Here the gripper moves sideways instead. The common checker can stop at raise.
        end = check_stroke(rows, start, e["plan"], park=True)
    assert all(a["phase"] == "home" for a in rows[end:-6])
    assert all(a["phase"] == "settle" and a["action"] == HOME for a in rows[-6:])
    check = physical(case, r)
    # Use the unrounded extrema for thresholds.
    passed = (
        check["grounded"]
        and check["settled"]
        and all(
            math.dist(x["object"][:2], case["goal"][:2]) <= 0.007
            and abs(angle(x["object"][3] - case["goal"][2])) <= math.radians(7)
            for x in rows[-6:]
        )
    )
    claimed = check["claimed"]
    if claimed:
        e = observations[-1]
        assert math.dist(e["pad"], e["center"]) <= 0.0055 and abs(e["turn"]) <= 0.102
        assert "plan" not in e
    check.update(
        physical=passed,
        complete=claimed and passed,
        false_confirmation=claimed and not passed,
    )
    return dict(
        name=case["name"],
        shape=case["shape"],
        steps=len(rows),
        **check,
        unparked=observed[0] is not None,
        parked=observed[1] is not None,
        views=observed,
        strokes=len(estimates),
        planning_ms=estimates,
        status=r["result"]["status"],
        reason=r["result"]["reason"],
    )


def aggregate(rows):
    d = {
        k: sum(x[k] for x in rows)
        for k in (
            "unparked",
            "parked",
            "physical",
            "complete",
            "grounded",
            "false_confirmation",
        )
    }

    def probes(items):
        return dict(
            n=len(items),
            within=sum(x["gap_mm"] <= 7 and x["turn_deg"] <= 7 for x in items),
            **{
                k: stats(x[k] for x in items)
                for k in (
                    "flat_error_mm",
                    "position_mm",
                    "pad_error_mm",
                    "gap_mm",
                    "turn_deg",
                    "height_mm",
                    "fit_ms",
                )
            },
        )

    return dict(
        n=len(rows),
        **d,
        status=dict(Counter(x["status"] for x in rows)),
        initial=probes([r["views"][1] for r in rows if r["parked"]]),
        all_parked=probes([v for r in rows for v in r["views"][1:] if v]),
        by_shape={
            shape: [
                sum(x["complete"] for x in rows if x["shape"] == shape),
                sum(x["shape"] == shape for x in rows),
            ]
            for shape in sorted({x["shape"] for x in rows})
        },
        **{
            k: stats(x[k] for x in rows)
            for k in ("steps", "strokes", "position_mm", "yaw_deg", "max_rise_mm")
        },
        planning_ms=stats(t for r in rows for t in r["planning_ms"]),
    )


def canonical(x):
    if isinstance(x, dict):
        return {
            k: canonical(v)
            for k, v in x.items()
            if k not in ("fit_ms", "simulation_ms")
        }
    if isinstance(x, list):
        return [canonical(v) for v in x]
    return x


def check(report, simulate):
    study = read(report / "study.json")
    book = read(report / "protocol.json")
    assert study["schema"] == "rua-oblique-1" and set(book["batches"]) == {"dev", "new"}
    assert (
        digest(book) == study["protocol"]
        and fingerprint(report / ARCHIVE) == study["archive"]
    )
    v = book["batches"]["dev"]["version"]
    assert all(
        v[k] == val
        for k, val in dict(
            center_mm=7,
            yaw_deg=7,
            lift_mm=10,
            max_steps=600,
            max_contacts=5,
            hz=20,
            channel="RGB 640x480",
            stable_frames=6,
        ).items()
    )
    for filename, key in v["sources"].items():
        assert not Path(filename).is_absolute() and ".." not in Path(filename).parts
        assert fingerprint(ROOT / filename) == key
    if simulate:
        from rua_oblique_contact import manifest, run, cv2

        cv2.setNumThreads(1)
    groups = {}
    shapes = set()
    with lzma.open(report / ARCHIVE, "rt") as f:
        for label, m in book["batches"].items():
            assert m["split"] == label and m["version"] == v
            if simulate:
                assert m == manifest(label)
            counts = Counter(c["shape"] for c in m["cases"])
            assert not set(counts) & shapes
            shapes.update(counts)
            assert len(counts) == (2 if label == "dev" else 8)
            assert set(counts.values()) == ({5} if label == "dev" else {6})
            packets = []
            rows = []
            for i, c in enumerate(m["cases"]):
                split, index, record = json.loads(f.readline())
                assert (split, index) == (label, i)
                packets.append(record)
                rows.append(score(c, record))
                if simulate:
                    assert canonical(record) == canonical(run(c)), (label, index)
                    print("Replayed", label, index, flush=True)
            check_restart(packets, study["restarts"][label])
            groups[label] = dict(rows=rows, summary=aggregate(rows))
        assert not f.read(1)
    return dict(study=digest(study), batches=groups)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--pack-root", type=Path)
    ap.add_argument("--tag", default="a")
    ap.add_argument("--simulate", action="store_true")
    a = ap.parse_args()
    if a.pack_root:
        pack(a.pack_root, a.report, a.tag, schema="rua-oblique-1")
    result = check(a.report, a.simulate)
    if a.pack_root:
        store(a.report / "summary.json", result)
    assert result == read(a.report / "summary.json")
    for name, group in result["batches"].items():
        d = group["summary"]
        print(
            name,
            {k: v for k, v in d.items() if type(v) is int},
            d["initial"]["gap_mm"],
            d["initial"]["turn_deg"],
        )
