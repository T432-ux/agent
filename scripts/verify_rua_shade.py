"""Pre-register and score a paired, RGB-only second-look comparison."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
import lzma
from pathlib import Path
from statistics import median

from rua_dojo.protocol import read, digest, ROOT
from rua_runs import store
from verify_rua_outlines import match

if not __debug__:
    raise RuntimeError("Assertions required")

SOURCE = ROOT / "docs/agent-rua/dojo/surface"
REPORT = SOURCE / "shade"
PLANS = {
    "dev": (
        "surface-free-27b",
        9,
        "74da8c8607dc94d1906be690fb5f643c440a58af0d6798a1383cb531b575c48d",
    ),
    "new": (
        "surface-one-27b",
        25,
        "f71c4916cbca5b485eab2599fc2b31d22922a82ebe45695c0b1e9aac66ebd857",
    ),
}
FIRST = ("first", "brightness")
AFTER = ("cleared", "channels", "recent", "both")
RADIUS = 10


def design():
    scripts = (
        "rua_shade/extra.py",
        "rua_shade/memory.py",
        "rua_surface/tracking.py",
        "rua_surface/outline.py",
        "rua_dojo/vision.py",
        "rua_dojo/arm.py",
        "rua_parallax/optics.py",
        "verify_rua_outlines.py",
        "verify_rua_shade.py",
    )
    return dict(
        plans={k: list(v) for k, v in PLANS.items()},
        before=list(FIRST),
        after=list(AFTER),
        radius=RADIUS,
        scripts={
            k: sha256((ROOT / "scripts" / k).read_bytes()).hexdigest() for k in scripts
        },
    )


def scenes(which, folder=SOURCE):
    name, count, version = PLANS[which]
    meta = read(folder / "study.json")
    fp = folder / "episodes.jsonl.xz"
    assert sha256(fp.read_bytes()).hexdigest() == meta["sha256"]
    assert meta["groups"].count(name) == 1
    with lzma.open(fp, "rb") as f:
        for tag in meta["groups"]:
            line = f.readline()
            if tag == name:
                key, lock, _, episodes, *_ = json.loads(line)
                assert key == name and digest(lock["protocol"]) == version
                assert len(episodes) == count
                return episodes
    raise ValueError("No such run")


def frames(rows):
    events = [e for r in rows for e in r["events"] if e["event"] == "initial"]
    assert rows[0]["saved"] and rows[0]["tick"] == 0
    result = {"before": (0, rows[0]["images"]["cam_head"], None)}
    if events:
        (event,) = events
        t = event["tick"]
        assert t > 0 and rows[t]["saved"] and rows[t]["tick"] == t
        result["after"] = (
            t,
            rows[t]["images"]["cam_head"],
            [p["box"] for p in event["surfaces"].values()],
        )
    return result


def register(episodes, raw):
    assert len(episodes) == len(raw)
    data = []
    for rows, coords in zip(episodes, raw, strict=True):
        subset = frames(rows)
        entry = {}
        assert set(coords) == set(subset)
        for k, (t, h, _) in subset.items():
            points = coords[k]
            assert 1 <= len(points) <= 4 and len(set(map(tuple, points))) == len(points)
            assert all(
                type(x) is int and type(y) is int and 0 <= x < 640 and 0 <= y < 480
                for x, y in points
            )
            entry[k] = dict(tick=t, rgb=h, centres=points)
        data.append(entry)
    return data


def extract(folder, which, data):
    import numpy as np
    import cv2
    from rua_surface import outline
    from rua_shade import extra, memory

    cv2.setNumThreads(1)
    results = []
    for i, entry in enumerate(data):

        def load(label):
            desc = entry[label]
            path = folder / PLANS[which][0] / f"{i:03d}" / f"rgb-{desc['tick']:04d}.npz"
            with np.load(path, allow_pickle=False) as f:
                im = f["cam_head"]
            assert sha256(im.tobytes()).hexdigest() == desc["rgb"]
            return im

        original = load("before")
        old = outline.detect(original)
        bright, _ = extra.supplement(original, old)
        groups = dict(first=old, brightness=bright)
        if "after" in entry:
            image = load("after")
            visible = outline.detect(image)
            side, _ = extra.supplement(image, visible)
            more, _ = memory.supplement(image, visible, old)
            all_items, _ = memory.supplement(image, side, old)
            groups.update(cleared=visible, channels=side, recent=more, both=all_items)
        results.append(
            {k: [list(x.box) for x in v.values()] for k, v in groups.items()}
        )
    return results


def measure(points, boxes):
    assert all(
        len(b) == 4
        and all(type(a) is int for a in b)
        and 0 <= x < 640
        and 0 <= y < 480
        and 0 < w <= 640 - x
        and 0 < h <= 480 - y
        for b in boxes
        for x, y, w, h in [b]
    )
    matched = match(points, boxes, RADIUS)
    return dict(
        references=len(points),
        found=len(boxes),
        correct=len(matched),
        extra=len(boxes) - len(matched),
        missed=len(points) - len(matched),
        full=len(matched) == len(points) == len(boxes),
        pairs=matched,
    )


def summary(data, boxes, episodes):
    scores = []
    for entry, options, ep in zip(data, boxes, episodes, strict=True):
        assert set(options) == set(FIRST + (AFTER if "after" in entry else ()))
        assert options["brightness"][: len(options["first"])] == options["first"]
        if "after" in entry:
            assert frames(ep)["after"][2] == options["cleared"]
            for new, old in (
                ("recent", "cleared"),
                ("channels", "cleared"),
                ("both", "channels"),
            ):
                assert options[new][: len(options[old])] == options[old]
        scores.append(
            {
                k: measure(entry["before" if k in FIRST else "after"]["centres"], v)
                for k, v in options.items()
            }
        )
    totals = {}
    for name in FIRST + AFTER:
        values = [row[name] for row in scores if name in row]
        errors = [d for z in values for _, _, d in z["pairs"]]
        totals[name] = dict(
            frames=len(values),
            median_px=median(errors) if errors else None,
            **{
                k: sum(z[k] for z in values)
                for k in ("references", "found", "correct", "extra", "missed", "full")
            },
        )
    changes = {}
    for a, b in (
        ("first", "brightness"),
        ("first", "cleared"),
        *(("cleared", v) for v in AFTER[1:]),
    ):
        paired = [
            (i, row[a]["full"], row[b]["full"])
            for i, row in enumerate(scores)
            if b in row
        ]
        changes[f"{a}-{b}"] = dict(
            n=len(paired),
            gained=[i for i, x, y in paired if not x and y],
            lost=[i for i, x, y in paired if x and not y],
            retained=sum(x and y for i, x, y in paired),
        )
    return dict(totals=totals, changes=changes, rows=scores)


def now():
    return datetime.now(timezone.utc).isoformat()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, default=REPORT)
    parser.add_argument("--batch", choices=PLANS)
    parser.add_argument("--local", type=Path)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--lock", action="store_true")
    action.add_argument("--annotate", type=Path)
    action.add_argument("--save", action="store_true")
    args = parser.parse_args()
    d = args.report
    protocol = d / "protocol.json"
    if args.lock:
        d.mkdir(exist_ok=True, parents=True)
        for name, count, version in PLANS.values():
            current = read(args.local / (name + "-protocol.json"))["protocol"]
            assert digest(current) == version and len(current["layouts"]) == count
        store(protocol, dict(when=now(), design=design()))
    lock = read(protocol)
    assert lock["design"] == design()
    if args.lock:
        print(lock["when"], digest(lock))
        return
    if (args.annotate or args.save) and not args.batch:
        parser.error("Register and measure one batch at a time")
    for which in [args.batch] if args.batch else PLANS:
        episodes = scenes(which)
        manual = d / (which + "-centres.json")
        score = d / (which + "-scores.json")
        if args.annotate:
            store(
                manual,
                dict(
                    when=now(),
                    protocol=digest(lock),
                    data=register(episodes, read(args.annotate)),
                ),
            )
        ref = read(manual)
        raw = [{k: v["centres"] for k, v in entry.items()} for entry in ref["data"]]
        assert ref["data"] == register(episodes, raw)
        assert ref["when"] >= lock["when"] and ref["protocol"] == digest(lock)
        if args.annotate:
            print(which, len(raw), ref["when"], digest(ref))
            continue
        if args.save and not args.local:
            parser.error("Need the local images to score the locked annotations")
        if args.local:
            expected = extract(args.local, which, ref["data"])
            if args.save:
                store(
                    score,
                    dict(
                        when=now(),
                        source=digest(ref),
                        boxes=expected,
                        **summary(ref["data"], expected, episodes),
                    ),
                )
        out = read(score)
        assert out["when"] >= ref["when"]
        assert out == dict(
            when=out["when"],
            source=digest(ref),
            boxes=out["boxes"],
            **summary(ref["data"], out["boxes"], episodes),
        )
        if args.local:
            assert expected == out["boxes"]
        print(which, out["totals"], out["changes"])


if __name__ == "__main__":
    main()
