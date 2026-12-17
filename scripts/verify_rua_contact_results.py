"""Reconcile independent manipulation protocols and time-aligned examples.

Do not splice these extra interventions into the primary RoboDojo study.
"""

import argparse
from hashlib import sha256
import json
import lzma
from pathlib import Path
import re

from rua_dojo.protocol import digest, read
from rua_runs import line, store
from verify_rua_dojo import REPORT, CAMERAS
import verify_rua_glide as glide
import verify_rua_tap as tap
import verify_rua_panel as panel
import verify_rua_surface as surface
import verify_rua_fusion as fusion
import verify_rua_survey as survey
import verify_rua_layout as layout
import verify_rua_readback as readback
import verify_rua_vantage as vantage

if not __debug__:
    raise RuntimeError("Assertions required")

EXAMPLES = {
    "glide": ("turn", "steer-first-27b", 0),
    "tap": ("count", "pulse-start-27b", 0),
    "surface": ("transfer", "surface-free-27b", 3),
    "survey": ("shovel", "survey-hold-27b", 1),
}


def verify_movie(d, stem, batch, index=0):
    m = read(d / (stem + ".json"))
    assert m["sha256"] == sha256((d / (stem + ".mp4")).read_bytes()).hexdigest()
    verify_timing(m)
    tag, lock, result, episodes, *_ = batch
    p = lock["protocol"]
    assert (
        m["name"] == tag
        and m["layout"] == index
        and m["layout_sha"] == p["layouts"][index]
    )
    assert all(m[k] == p[k] for k in ("task", "adapter", "profile", "seed"))
    assert m["native"] == result["details"][str(index)] and m["native"]["success"]
    rows = episodes[index]
    assert sha256(b"".join(map(line, rows))).hexdigest() == m["control_sha"]
    assert sum(r["action"] is not None for r in rows) == m["steps"]
    assert len(rows) == m["recorded"] and sum(r["saved"] for r in rows) == m["saved"]
    assert rows[0]["instruction"] == m["instruction"]

    def events(label):
        return [e for r in rows for e in r["events"] if e["event"] == label]

    if stem == "turn":
        assert m["estimates"] == events("measure")
        assert m["commands"] == [
            {k: r[k] for k in ("side", "tick", "ticks", "residual", "path")}
            for r in events("propose")
        ]
        assert m["model_ms"] == glide.check_trace(rows, steer=True)["model_ms"]
    elif stem == "count":
        assert m["result"] == tap.check_trace(rows, pulse=True)
        assert m["bindings"] == events("bind") and m["lowest"] == events("bottom")
        assert m["release"] == events("released")
    elif stem == "transfer":
        assert m["result"] == surface.check_trace(rows)
        assert m["placements"] == events("placement") and m["handoff"] == events(
            "handoff"
        )
        assert [m["assembled"]] == events("assembled")
        assert events("program")[0]["order"] == ["C", "A", "B"]
    elif stem == "shovel":
        assert m["result"] == survey.check_trace(rows)
        assert [m["regions"]] == events("regions") and [m["stereo"]] == events("stereo")
        assert [m["pinch"]] == events("pinch") and m["result"]["detail"][
            "proposal"
        ] == "J"
        assert not events("held") and rows[-1]["phase"] == "lift"
        for data in m["cameras"].values():
            pairs = data["paired"]
            for delta, r in pairs.items():
                assert r["zero"] == [
                    z
                    for z, row in zip(
                        pairs["0"]["zero"],
                        (row for row in rows if row["saved"]),
                        strict=True,
                    )
                    if 0 <= row["tick"] + int(delta) < data["frames"]
                ]
    else:
        raise ValueError("Unknown demonstration")
    return dict(
        sha256=m["sha256"],
        steps=m["steps"],
        saved=m["saved"],
        fps=m["fps"],
        frames=m["frames"],
        wall_ms=round((rows[-1]["done"] - rows[0]["started"]) / 1e6, 3),
    )


def verify_timing(m):
    assert m["fps"] == 25 and m["steps"] > 0
    assert all(
        str(int(t)) == t and 0 <= int(t) <= m["steps"] and type(n) is int and n > 0
        for t, n in m["holds"].items()
    )
    assert m["frames"] == m["steps"] + 1 + sum(m["holds"].values())
    assert set(m["cameras"]) == CAMERAS
    for v in m["cameras"].values():
        assert v["frames"] == m["steps"] + 1 and re.fullmatch(
            "[a-f0-9]{64}", v["sha256"]
        )
        err = v["errors"]
        assert set(err) == set(map(str, range(-2, 3)))
        if "paired" not in v:
            assert 0 <= err["0"] < min(6, *(v for k, v in err.items() if k != "0"))
            continue
        pairs = v["paired"]
        assert pairs.keys() == err.keys() and 0 <= err["0"] < 6
        for k, delta in pairs.items():
            ref, shift = delta["zero"], delta["shifted"]
            assert len(ref) == len(shift) >= 3
            assert all(0 <= x <= 255 for x in ref + shift)
            assert round(sum(shift) / len(shift), 5) == err[k]
            if k == "0":
                assert ref == shift
            else:
                assert sum(ref) < sum(shift)


def record(name, p, rows):
    assert (
        p["profile"] == "27b"
        and p["engine"] == "compat-6.0.1"
        and p["tensor_placement"]["cpu_blocks"] == 18
    )
    assert len(rows) == len(p["layouts"]) and rows
    assert [r["layout"] for r in rows] == list(range(len(rows)))
    assert [r["layout"] for r in rows if r["dev"]] == p["development_ids"]
    return dict(
        batch=name,
        task=p["task"],
        adapter=p["adapter"],
        seed=p["seed"],
        n=len(rows),
        dev=sum(r["dev"] for r in rows),
        native=sum(r["native"] for r in rows),
        new_success=sum(r["native"] and not r["dev"] for r in rows),
        moves=sum(r["steps"] > 0 for r in rows),
        false_claim=sum(
            (r["claimed"] if "claimed" in r else r["claim"]) and not r["native"]
            for r in rows
        ),
        registration=digest(p),
    )


def unpack(d, sub, grade, compare):
    records = []
    metadata = read(d / "study.json")
    names = metadata["groups"]
    assert names and len(set(names)) == len(names)
    archive = d / "episodes.jsonl.xz"
    assert sha256(archive.read_bytes()).hexdigest() == metadata["sha256"]
    results, plans = {}, {}
    example = None
    seen = set()
    with lzma.open(archive, "rt", encoding="utf8") as f:
        for name in names:
            batch = json.loads(f.readline())
            assert batch[0] == name
            result = grade(batch, None)
            p = batch[1]["protocol"]
            key = (p["task"], p["seed"], p["adapter"])
            if key in seen:
                raise ValueError(
                    "A repeated batch cannot fill positions in this report"
                )
            seen.add(key)
            plans[name] = p
            results[name] = result
            records.append(record(name, p, result["rows"]))
            if sub in EXAMPLES and name == EXAMPLES[sub][1]:
                example = verify_movie(
                    d / "example", EXAMPLES[sub][0], batch, EXAMPLES[sub][2]
                )
        assert not f.read(1)
    assert (example is not None) == (sub in EXAMPLES)
    pairs = compare(results, plans, metadata["pairs"])
    assert dict(study=digest(metadata), results=results, pairs=pairs) == read(
        d / "outcomes.json"
    )
    return dict(records=records, example=example, study=digest(metadata))


def check(root):
    sections = {"glide": (glide.grade, glide.compare), "tap": (tap.grade, tap.separate)}
    for name, module in (
        ("panel", panel),
        ("surface", surface),
        ("surface/shade/native", fusion),
        ("survey", survey),
        ("layout", layout),
        ("layout/readback/native", readback),
        ("vantage", vantage),
    ):
        if (root / name / "study.json").exists():
            sections[name] = (module.grade, panel.check_joint)
    return {sub: unpack(root / sub, sub, *methods) for sub, methods in sections.items()}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--write", type=Path)
    args = ap.parse_args()
    audit = check(args.report)
    if args.write:
        store(args.write, audit)
    assert read(args.write or args.report / "contact.json") == audit
    for k, v in audit.items():
        print(
            k, [(z["batch"], z["native"], z["n"]) for z in v["records"]], v["example"]
        )
