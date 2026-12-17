"""Score image-space detections against withheld human centre clicks, never policy inputs."""

import argparse
from hashlib import sha256
from itertools import permutations
from math import dist
from pathlib import Path
from statistics import median
from rua_dojo.protocol import ROOT, read, digest
from rua_runs import store
from verify_rua_dojo import REPORT
from verify_rua_fluid import select

MANUAL = "f812c59b1338530c7ca2817545e8ba794e525d42f38e0022d4dcc17bf075a12c"
POLICIES = ("initial", "highlights", "outline")


def match(refs, boxes, gate):
    targets = [(x + (w - 1) / 2, y + (h - 1) / 2) for x, y, w, h in boxes]
    if not (1 <= len(refs) <= 4 and len(boxes) <= 12 and 0 < gate <= 20):
        raise ValueError("Unexpected matching problem")
    # Include dummy detections so even one high-quality match can count.
    best = (1, 0)
    for choice in permutations(range(max(len(refs), len(boxes))), len(refs)):
        points = [
            (j, k, dist(r, targets[k]))
            for j, (r, k) in enumerate(zip(refs, choice))
            if k < len(boxes)
        ]
        keep = [x for x in points if x[2] <= gate]
        score = (-len(keep), sum(x[2] for x in keep))
        if score < best:
            best = score
            selected = keep
    return [list(x) for x in selected]


def extract(meta, local):
    import cv2
    import numpy as np
    from rua_dojo_follow import photometry as previous
    from rua_surface import outline

    cv2.setNumThreads(1)
    result = {}
    for i, m in meta["data"].items():
        folder = local / meta["name"] / f"{int(i):03d}"
        with np.load(folder / "rgb-0000.npz", allow_pickle=False) as source:
            rgb = source["cam_head"]
        assert sha256(rgb.tobytes()).hexdigest() == m["rgb_sha"]
        from rua_dojo.vision import detect

        options = [
            detect(rgb),
            previous.detect(previous.highlights(rgb)),
            outline.detect(rgb),
        ]
        result[i] = {
            k: [list(item.box) for item in items.values()]
            for k, items in zip(POLICIES, options, strict=True)
        }
    return result


def summary(meta, boxes):
    assert boxes.keys() == meta["data"].keys()
    rows = {}
    totals = {}
    for k in POLICIES:
        all_refs = []
        proposed = 0
        correct = 0
        full = 0
        distances = []
        for i, m in meta["data"].items():
            assert set(boxes[i]) == set(POLICIES)
            current = boxes[i][k]
            assert all(
                len(b) == 4
                and all(type(x) is int for x in b)
                and a >= 0
                and y >= 0
                and 0 < w <= 640 - a
                and 0 < h <= 480 - y
                for b in current
                for a, y, w, h in [b]
            )
            pairs = match(m["centres"], current, meta["gate_px"])
            rows.setdefault(i, {})[k] = pairs
            all_refs.extend(m["centres"])
            proposed += len(current)
            correct += len(pairs)
            distances.extend(d for _, _, d in pairs)
            full += len(pairs) == len(current) == len(m["centres"])
        totals[k] = dict(
            reference=len(all_refs),
            proposed=proposed,
            matched=correct,
            missed=len(all_refs) - correct,
            extra=proposed - correct,
            exact_frames=full,
            median_px=median(distances) if distances else None,
        )
    return dict(totals=totals, matches=rows)


def verify(folder, primary, *, local=None, save=False):
    path = folder / "manual.json"
    meta = read(path)
    assert sha256(path.read_bytes()).hexdigest() == MANUAL
    assert (
        sha256((ROOT / "scripts/rua_surface/outline.py").read_bytes()).hexdigest()
        == meta["source"]
    )
    assert sorted(map(int, meta["data"])) == list(range(9, 25))
    target = folder / "detection.json"
    if save:
        if local is None:
            raise ValueError("Need local simulator images")
        boxes = extract(meta, local)
        store(
            target, dict(registration=digest(meta), boxes=boxes, **summary(meta, boxes))
        )
    record = read(target)
    boxes = record["boxes"]
    assert (
        dict(registration=digest(meta), boxes=boxes, **summary(meta, boxes)) == record
    )
    if local is not None and not save:
        assert extract(meta, local) == boxes
    key = meta["name"]
    _, result, episodes = select(primary, {key})[key]
    assert len(episodes) == len(result["details"]) == 25
    for i, r in meta["data"].items():
        row = episodes[int(i)][0]
        assert r["rgb_sha"] == row["images"]["cam_head"]
        assert row["events"][0]["event"] == "initial"
        assert boxes[i]["initial"] == [
            p["box"] for p in row["events"][0]["surfaces"].values()
        ]
    return record["totals"]


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--report", type=Path, default=REPORT / "surface")
    p.add_argument("--primary", type=Path, default=REPORT)
    p.add_argument("--local", type=Path)
    p.add_argument("--save", action="store_true")
    a = p.parse_args()
    print(verify(a.report, a.primary, local=a.local, save=a.save))
