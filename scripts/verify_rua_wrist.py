"""Audit real wrist observations without inference. Optionally reconstruct all input bytes."""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
import lzma
import math
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/rua_wrist"))
from gaps import opinion, reduce  # noqa: E402
from windows import (  # noqa: E402
    content_hash,
    signature,
    select,
    schedule,
    DATASET,
    REVISION,
    DEV,
    LONG,
    SHORT,
)
from rua_transfer.serve_models import spec  # noqa: E402
from verify_rua_stream import stats, ms, read  # noqa: E402

REPORT = ROOT / "docs/agent-rua/wrist"
ARCHIVE = "observations.json.xz"
MODES = ("last", "pair", "clip", "measured")
PROFILES = ("4b", "27b")
if not __debug__:
    raise RuntimeError("Run without -O")


def encode(value):
    return (
        json.dumps(value, separators=(",", ":"), allow_nan=False, ensure_ascii=False)
        + "\n"
    ).encode()


def pack(root, report, splits):
    report.mkdir(parents=True, exist_ok=True)
    data = dict(lag=read(root / "lag.json"), panels={})
    if "unseen" in splits and (root / "geometry-first.json").exists():
        data["timing"] = read(root / "geometry-first.json")
    for split in splits:
        name = f"protocol-{split}.json"
        protocol = read(root / name)
        (report / name).write_text(json.dumps(protocol, indent=2) + "\n")
        panel = read(root / split / "selection.json")
        assert protocol == panel["protocol"]
        panel["batches"] = {}
        for profile in PROFILES:
            for mode in MODES:
                key = f"{profile}-{mode}"
                d = root / f"{profile}-{split}-{mode}"
                rows = [
                    read(d / f"{i:04}.json") for i, _ in enumerate(panel["windows"])
                ]
                restart = sorted(
                    [read(p) for p in d.glob("resume-*.json")],
                    key=lambda z: len(z["prior"]),
                )
                panel["batches"][key] = dict(
                    manifest=read(d / "manifest.json"),
                    completed=read(d / "completed.json"),
                    restart=restart,
                    rows=rows,
                )
        data["panels"][split] = panel
    raw = encode(data)
    if b"/home/" in raw or b"base64," in raw:
        raise ValueError("Only public evidence and hashes should be packaged")
    path = report / ARCHIVE
    with lzma.open(path, "xb", preset=5) as f:
        f.write(raw)
    path.with_suffix(".xz.sha256").write_text(f"{signature(path)}  {ARCHIVE}\n")


def subset(rows):
    count = Counter()
    groups = defaultdict(list)
    for item, expected, actual in rows:
        key = item["file"], item["side"], item["end"]
        count[expected, actual] += 1
        groups[key].append(expected == actual)
    assert all(len(seq) == 2 for seq in groups.values())

    def accuracy(code):
        return [count[code, code], sum(v for (y, _), v in count.items() if y == code)]

    return dict(
        n=len(rows),
        correct=sum(a == b for _, a, b in rows),
        pairs=len(groups),
        both=sum(all(seq) for seq in groups.values()),
        closing=accuracy("C"),
        opening=accuracy("O"),
        steady=accuracy("S"),
        false_motion=count["S", "C"] + count["S", "O"],
        reversed=count["C", "O"] + count["O", "C"],
        abstained=sum(a == "X" for _, _, a in rows),
    )


def summarize(selection, predictions):
    recordings = selection["records"]
    rows = [
        (item, item["target"], answer)
        for item, answer in zip(selection["windows"], predictions, strict=True)
    ]
    result = subset(rows)
    for field in ("robot", "task"):
        result[field] = {
            name: subset(
                [row for row in rows if recordings[row[0]["file"]][field] == name]
            )
            for name in sorted({r[field] for r in recordings})
        }
    return result


def check_protocol(panel, split, version, current):
    lock = panel["protocol"]
    index = lock["index"]
    assert (
        index["split"] == split
        and index["source"] == DATASET
        and index["revision"] == REVISION
    )
    assert lock["version"] == version and version["modes"] == list(MODES)
    assert version["profiles"] == {p: spec(p) for p in PROFILES}
    if current:
        for rel, code in version["sources"].items():
            assert not Path(rel).is_absolute() and ".." not in Path(rel).parts
            if signature(ROOT / rel) != code:
                raise ValueError("Source drift: " + rel)
    entries = index["recordings"]
    assert (
        len(entries)
        == len({q["task"] for q in entries})
        == {"dev": 3, "unseen": 15, "repeat": 18}[split]
    )
    assert index["episode"] == (37 if split == "repeat" else 0)
    for item, recording in zip(entries, panel["records"], strict=True):
        path = f"data/RoboDojo_real/{item['task']}/{item['robot']}/data/episode_{index['episode']:07d}.hdf5"
        assert item["path"] == path and re.fullmatch("[a-f0-9]{64}", item["sha256"])
        assert item["robot"] in ("piper_x", "piper", "arx_x5")
        assert split == "repeat" or (split == "dev") == (item["task"] in DEV)
        assert item == {k: v for k, v in recording.items() if k != "states"}
        assert set(recording["states"]) == {"left", "right"}
        assert all(
            math.isfinite(x) for seq in recording["states"].values() for x in seq
        )
    tasks = panel["windows"]
    assert tasks == schedule(panel["records"]) and len(tasks) > 0
    # Check the two classes directly at every admitted offset, independently
    # of the original deterministic sampler.
    cases = defaultdict(set)
    for t in tasks:
        key = t["file"], t["side"], t["end"]
        xs = panel["records"][key[0]]["states"][key[1]]
        for offset in range(13):
            end = t["end"] - offset
            start = end - t["span"]
            assert start >= 0
            if t["span"] == LONG:
                assert (t["target"] == "C" and xs[start] - xs[end] >= 0.15) or (
                    t["target"] == "O" and xs[end] - xs[start] >= 0.15
                )
            else:
                assert t["span"] == SHORT and t["target"] == "S"
                assert max(xs[start : end + 1]) - min(xs[start : end + 1]) <= 0.02
        cases[key].add(t["span"])
    assert all(s == {SHORT, LONG} for s in cases.values()) and len(cases) * 2 == len(
        tasks
    )


def score(panel):
    inputs = {}
    motions = {}
    terminal = {}
    out = {}
    selection = {k: v for k, v in panel.items() if k != "batches"}
    key = content_hash(selection)
    protocol = panel["protocol"]
    for profile in PROFILES:
        for mode in MODES:
            name = f"{profile}-{mode}"
            data = panel["batches"][name]
            assert data["manifest"] == dict(
                profile=profile,
                mode=mode,
                selection_sha256=key,
                version=protocol["version"],
                split=protocol["index"]["split"],
            )
            rows = data["rows"]
            for resume in data["restart"]:
                count = len(resume["prior"])
                assert 0 < count <= len(rows)
                assert resume["prior"] == [
                    sha256(encode(r)).hexdigest() for r in rows[:count]
                ]
            seen = {}
            calls = []
            for i, (t, q) in enumerate(zip(panel["windows"], rows, strict=True)):
                k = t["file"], t["side"], t["end"]
                if mode == "last" and k in seen:
                    prev = seen[k]
                    assert q == dict(reused=prev, text=rows[prev]["text"])
                    images = rows[prev]["images"]
                else:
                    seen[k] = i
                    assert q["started"] <= q["sent"] <= q["first"] <= q["end"]
                    assert q["text"] in ("O", "C", "S")
                    assert q["input_tokens"] > 0 and 0 < q["output_tokens"] <= 8
                    calls.append(q)
                    images = q["images"]
                    assert (
                        len(images)
                        == {"last": 1, "pair": 2, "clip": 5, "measured": 5}[mode]
                    )
                    assert all(
                        re.fullmatch("[a-f0-9]{64}", h)
                        for h in images + [q["request_sha256"]]
                    )
                    if mode == "measured":
                        features = q["features"]
                        assert len(features["samples"]) == 4
                        for step in features["samples"]:
                            assert (
                                -110 <= step["left"] <= 110
                                and -110 <= step["right"] <= 110
                            )
                            assert len(step["confidence"]) == 2
                            assert all(-0.001 <= s <= 1.001 for s in step["confidence"])
                        assert (
                            reduce(features["samples"])
                            == features
                            == motions.setdefault(i, features)
                        )
                    else:
                        assert q["features"] is None
                # Every compared model and method shares each overlapping PNG.
                slots = {1: (4,), 2: (0, 4), 5: (0, 1, 2, 3, 4)}[len(images)]
                for slot, image in zip(slots, images, strict=True):
                    assert inputs.setdefault((i, slot), image) == image
                assert terminal.setdefault(k, images[-1]) == images[-1]
            a = summarize(selection, [q["text"] for q in rows])
            assert data["completed"] == dict(
                requests=len(calls), n=a["n"], correct=a["correct"]
            )
            assert len(calls) == (a["pairs"] if mode == "last" else a["n"])
            if mode == "last":
                assert not a["both"]
            a.update(
                requests=len(calls),
                first_ms=stats(ms(q["first"] - q["sent"]) for q in calls),
                response_ms=stats(ms(q["end"] - q["sent"]) for q in calls),
                with_encoding_ms=stats(ms(q["end"] - q["started"]) for q in calls),
                input_tokens=sum(q["input_tokens"] for q in calls),
                output_tokens=sum(q["output_tokens"] for q in calls),
            )
            out[name] = a
    out["geometry"] = summarize(
        selection, [opinion(motions[i]) for i in range(len(panel["windows"]))]
    )
    return out


def replay(folder, panel, lag):
    # Delayed imports keep the ordinary audit Python-standard-library-only.
    import cv2
    from run_wrist import packet, request_hash, wrist
    from alignment import response

    cv2.setNumThreads(1)
    source = select(folder, panel["protocol"]["index"])
    assert panel["records"] == source
    if panel["protocol"]["index"]["split"] == "dev":
        assert lag == list(response(folder, panel["protocol"]))
    with wrist(folder, source) as fetch:
        for i, t in enumerate(panel["windows"]):
            imgs = fetch(t)
            for profile in PROFILES:
                for mode in MODES:
                    data = panel["batches"][profile + "-" + mode]["rows"]
                    q = data[i]
                    if "reused" in q:
                        q = data[q["reused"]]
                    body, images, features = packet(imgs, profile, mode)
                    assert images == q["images"] and features == q["features"]
                    assert request_hash(body) == q["request_sha256"]
    print(
        "Matched all selected camera frames, measurements and model requests.",
        flush=True,
    )


def read_archive(report):
    path = report / ARCHIVE
    assert signature(path) == path.with_suffix(".xz.sha256").read_text().split()[0]
    return json.loads(lzma.decompress(path.read_bytes()))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--pack-root", type=Path)
    ap.add_argument(
        "--splits",
        nargs="+",
        choices=("dev", "unseen", "repeat"),
        default=["dev", "unseen"],
    )
    ap.add_argument(
        "--data",
        type=Path,
        help="Also decode original HDF5 records and reconstruct every request",
    )
    ap.add_argument("--records-only", action="store_true")
    a = ap.parse_args()
    if a.pack_root:
        pack(a.pack_root, a.report, a.splits)
    study = read_archive(a.report)
    panels = study["panels"]
    version = panels["dev"]["protocol"]["version"]
    lag = study["lag"]
    assert {(q["task"], q["side"]) for q in lag} == {
        (k, s) for k in DEV for s in ("left", "right")
    }
    all_tasks = set()
    summary = {}
    for split, panel in panels.items():
        assert read(a.report / f"protocol-{split}.json") == panel["protocol"]
        check_protocol(panel, split, version, not a.records_only)
        if split != "repeat":
            tasks = {u["task"] for u in panel["records"]}
            assert not tasks & all_tasks
            all_tasks.update(tasks)
        stats_by_mode = summary[split] = score(panel)
        if split == "unseen" and "timing" in study:
            timing = study["timing"]
            rows = panel["batches"]["4b-measured"]["rows"]
            times = timing["timing_ms"]
            assert len(times) == len(rows) and all(
                math.isfinite(k) and k > 0 for k in times
            )
            for first, task, row in zip(
                timing["rows"], panel["windows"], rows, strict=True
            ):
                assert first["task"] == task and first["features"] == row["features"]
                assert first["response"] == opinion(row["features"])
            stats_by_mode["geometry"]["measure_ms"] = stats(times)
        if a.data:
            replay(a.data, panel, lag)
        for name, r in stats_by_mode.items():
            print(
                split,
                name,
                r["correct"],
                "/",
                r["n"],
                "pairs",
                r["both"],
                "/",
                r["pairs"],
                "false motion",
                r["false_motion"],
            )
    assert len(all_tasks) in (3, 18)
    path = a.report / "summary.json"
    if a.pack_root:
        path.write_text(json.dumps(summary, indent=2) + "\n")
    assert summary == read(path)
    print(
        "Verified offline wrist sequence analysis. No robot commands or new inference."
    )


if __name__ == "__main__":
    main()
