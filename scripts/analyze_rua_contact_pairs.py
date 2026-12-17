"""Recheck shared development layouts across separate manipulation studies.

Published run lengths need not match. Only explicitly specified prefixes are
paired. A task key or a similar appearance is not evidence of a paired scene.
"""

import argparse
from collections import defaultdict
from hashlib import sha256
import json
import lzma
from math import isfinite
from pathlib import Path

from rua_pairs import matched
from rua_runs import store
import verify_rua_dojo as original
from verify_rua_dojo import CAMERAS, REPORT, check_result, digest, read
import verify_rua_panel as panel
import verify_rua_survey as survey
import verify_rua_surface as surface
import verify_rua_glide as glide
import verify_rua_tap as tap
import verify_rua_layout as layout

if not __debug__:
    raise RuntimeError("Assertions required")

# Fixed after observing development results. Do not add or remove individual rows.
COMPARISONS = (
    ("free27-local-c18", "surface-free-27b", 9),
    ("lift27-local-c18", "survey-hold-27b", 8),
    ("panel-free-27b", "surface-free-27b", 3),
    ("panel-order-27b", "surface-order-27b", 3),
    ("panel-hold-27b", "survey-hold-27b", 2),
    ("steer-first-27b", "panel-turn-27b", 2),
    ("panel-mixed-27b", "layout-swap-27b", 1),
    ("panel-symbol-27b", "layout-equation-27b", 1),
)
# This pair has matching layout and language but different dependency manifests.
EXCLUDED = ("pulse-start-27b", "panel-count-27b", 1)
# Allow only the policy definition, analysis plan and declared sample to differ.
VARIABLES = frozenset(
    (
        "sources",
        "schema",
        "adapter",
        "analysis",
        "menu",
        "control_change",
        "layouts",
        "development_ids",
    )
)
GRADERS = dict(
    panel=panel, survey=survey, surface=surface, glide=glide, tap=tap, layout=layout
)


def folders():
    grouped = defaultdict(set)
    for a, b, _ in (*COMPARISONS, EXCLUDED):
        for name in (a, b):
            key = name.split("-")[0]
            sub = {"free27": "", "lift27": "", "pulse": "tap", "steer": "glide"}.get(
                key, key
            )
            grouped[sub].add(name)
    return grouped


def read_runs(root, sub, names):
    folder = root / sub
    study = read(folder / "study.json")
    archive = folder / ("episodes.jsonl.xz" if sub else original.ARCHIVE)
    assert sha256(archive.read_bytes()).hexdigest() == study["sha256"]
    published = read(folder / ("outcomes.json" if sub else "summary.json"))
    assert published["study"] == digest(study)
    tags = study["groups" if sub else "batches"]
    assert all(tags.count(k) == 1 for k in names)
    if not sub:
        assert names <= set(study["current"])
    result = {}
    with lzma.open(archive, "rb") as f:
        for tag in tags:
            line = f.readline()
            if tag not in names:
                continue
            batch = json.loads(line)
            name, lock, record, episodes, *_ = batch
            assert name == tag and name not in result
            p = lock["protocol"]
            if sub:
                grade = GRADERS[sub].grade(batch, None)
                assert grade == published["results"][name]
                assert not grade["continuations"]
            else:
                assert len(batch) == 4 and p["sources"] == original.files(
                    p.get("adapter", "AgentRUA")
                )
                grade = original.grade(p, record, episodes)
                ref = published["runs"][name]
                assert digest(lock) == ref["registration"]
                assert all(ref[k] == v for k, v in grade.items())
                assert grade["aligned"] and not grade["extra"]
            native = check_result(record)
            assert len(native) == len(episodes) <= len(p["layouts"])
            assert [x["layout_id"] for x in native] == list(range(len(native)))
            assert all("error" not in v for v in native)
            result[name] = (p, episodes, native)
        assert not f.read(1)
    return result


def conditions(a, b, n):
    def fixed(p):
        return {k: v for k, v in p.items() if k not in VARIABLES}

    if type(n) is not int or n < 1 or fixed(a) != fixed(b):
        raise ValueError("Different engine, task or controller environment")
    if (
        a["profile"] != "27b"
        or a["engine"] != "compat-6.0.1"
        or a["seed"] != 0
        or a["tensor_placement"]["cpu_blocks"] != 18
    ):
        raise ValueError("Unexpected study conditions")
    same = a["layouts"][:n]
    if len(same) != n or len(set(same)) != n or same != b["layouts"][:n]:
        raise ValueError("Layout fingerprints are missing, duplicated or reordered")
    if not all(i in b["development_ids"] for i in range(n)):
        raise ValueError("Only development layouts can be compared here")
    return digest([fixed(a), same])


def inputs(u, v):
    if not u["instruction"] or u["instruction"] != v["instruction"]:
        raise ValueError("Different language request")
    for r in (u, v):
        assert r["tick"] == 0 and r["saved"] and set(r["images"]) == CAMERAS
    a, b = u["state"], v["state"]
    assert a.keys() == b.keys()
    changes = [abs(x - y) for k in a for x, y in zip(a[k], b[k], strict=True)]
    assert changes and all(isfinite(x) for x in changes)
    return dict(
        words=u["instruction"],
        state_linf=max(changes),
        identical=sorted(k for k in CAMERAS if u["images"][k] == v["images"][k]),
        source=digest([u["images"], v["images"]]),
    )


def imaging(root, a, b, i, u, v):
    import numpy as np

    def read_rgb(name, meta):
        file = root / name / f"{i:03}" / "rgb-0000.npz"
        with np.load(file, allow_pickle=False) as archive:
            out = {k: archive[k] for k in sorted(CAMERAS)}
        assert all(
            img.dtype == np.uint8
            and sha256(img.tobytes()).hexdigest() == meta["images"][k]
            for k, img in out.items()
        )
        return out

    x, y = read_rgb(a, u), read_rgb(b, v)
    result = {}
    for k in x:
        assert x[k].shape == y[k].shape and x[k].shape[2] == 3
        diff = np.abs(x[k].astype("int16") - y[k].astype("int16"))
        result[k] = dict(
            values=diff.size,
            total=int(diff.sum()),
            pixels_over_16=int((diff.max(2) > 16).sum()),
        )
    return result


def pair(runs, a, b, n, observations, local):
    xp, x, U = runs[a]
    yp, y, V = runs[b]
    signature = conditions(xp, yp, n)
    if min(len(x), len(y)) != n:
        raise ValueError("Prefix must be the entire common overlap")
    cases = []
    for i in range(n):
        u, v = x[i][0], y[i][0]
        assert all(
            len({r["instruction"] for r in group}) == 1 for group in (x[i], y[i])
        )
        info = inputs(u, v)
        key = a + "/" + b + "/" + str(i)
        if local is not None:
            observations[key] = imaging(local, a, b, i, u, v)
        stats = observations[key]
        assert set(stats) == CAMERAS
        for cam, d in stats.items():
            count = d["values"]
            total, large = d["total"], d["pixels_over_16"]
            assert all(type(q) is int for q in (count, total, large))
            assert count > 0 and count % 3 == 0 and 0 <= large <= count // 3
            assert 17 * large <= total <= large * 3 * 255 + (count - 3 * large) * 16
            assert (total == 0) == (cam in info["identical"])
        cases.append(dict(layout=i, **info, pixels=stats))

    def binary(native):
        return {i: native[i]["success"] for i in range(n)}

    result = matched(binary(U), binary(V))
    # No significance tests on a small set specifically used to develop the method.
    result.pop("mcnemar_two_sided")
    return dict(
        left=a,
        right=b,
        task=xp["task"],
        common=signature,
        observed=[len(x), len(y)],
        registered=[len(xp["layouts"]), len(yp["layouts"])],
        subset=result,
        identical=sum(len(c["identical"]) == len(CAMERAS) for c in cases),
        mean_head_difference=sum(c["pixels"]["cam_head"]["total"] for c in cases)
        / sum(c["pixels"]["cam_head"]["values"] for c in cases),
        cases=cases,
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, default=REPORT)
    p.add_argument("--output", type=Path, default=REPORT / "contact-pairs.json")
    p.add_argument("--local", type=Path)
    p.add_argument("--write", action="store_true")
    a = p.parse_args()
    if a.write and not a.local:
        p.error("Local RGB observations required to write")
    runs = {}
    for sub, names in folders().items():
        runs.update(read_runs(a.root, sub, names))
    earlier, later, n = EXCLUDED
    first, second = runs[earlier][0], runs[later][0]
    assert (
        first["layouts"][:n] == second["layouts"][:n]
        and first["dependencies"] != second["dependencies"]
    )
    assert runs[earlier][1][0][0]["instruction"] == runs[later][1][0][0]["instruction"]
    pixels = {}
    if not a.local:
        for item in read(a.output):
            for row in item["cases"]:
                pixels[
                    item["left"] + "/" + item["right"] + "/" + str(row["layout"])
                ] = row["pixels"]
    result = [pair(runs, *p, pixels, a.local) for p in COMPARISONS]
    if a.write:
        store(a.output, result)
    assert result == read(a.output)
    for v in result:
        z = v["subset"]
        print(
            v["left"],
            v["right"],
            z["n"],
            z["left"],
            z["right"],
            z["counts"]["gained"],
            z["counts"]["lost"],
            v["identical"],
            round(v["mean_head_difference"], 3),
        )


if __name__ == "__main__":
    main()
