"""Use five wrist exposures first, escalate to denser sampling and then a VLM on disagreement."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
import lzma
import math
from pathlib import Path
import re
from time import monotonic_ns

from verify_rua_wrist import (
    ROOT,
    check_protocol,
    content_hash,
    ms,
    opinion,
    read,
    reduce,
    schedule,
    select,
    signature,
    stats,
    summarize,
)

if not __debug__:
    raise RuntimeError("The verifier requires assertions")

REPORT = ROOT / "docs/agent-rua/wrist/cascade"
TRIGGER = 32  # 5% of the standardized 640 px wrist image
ARCHIVE = "cascade.json.xz"


def suspect(obs):
    # Both pads should translate by similar amounts in opposite directions.
    # A peak right at the boundary can be a saturated search.
    if opinion(obs) == "X":
        return True
    return any(
        abs(m["left"] + m["right"]) > TRIGGER
        or max(abs(m["left"]), abs(m["right"])) >= 110
        for m in obs["samples"]
    )


def decide(frames, measure, ask):
    """No lengths of time, platform, recorded state, case IDs or labels cross here.

    The calling camera buffer supplies exactly nine decoded images. Start at
    five and only process the interleaved exposures if measurements conflict.
    The live path can return without ever building a model request.
    """
    if len(frames) != 9:
        raise ValueError("Need a full wrist window")
    start = monotonic_ns()
    five = measure(frames[::2])
    nine = q = None
    result = opinion(five)
    route = "five"
    if suspect(five):
        nine = measure(frames)
        if not suspect(nine) and opinion(nine) == result:
            route = "dense_check"
        else:
            route = "model"
            q = ask(frames[::2])
            result = q["text"]
    end = monotonic_ns()
    return dict(
        start=start,
        end=end,
        route=route,
        result=result,
        five=five,
        nine=nine,
        request=q,
    )


def save(path, value):
    with path.open("x", encoding="utf8") as f:
        json.dump(value, f, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        f.write("\n")


def lock_for(p):
    if p["index"]["split"] != "repeat" or p["index"]["episode"] != 37:
        raise ValueError("Use the independent episode from each recording series")
    return dict(
        acquisition=content_hash(p),
        source=signature(Path(__file__)),
        first_study=signature(ROOT / "docs/agent-rua/wrist/observations.json.xz"),
        profile="27b",
        trigger_px=TRIGGER,
        protocol=(
            "Development for routing includes all episode-0 results. Use untouched episode 37 of each of the "
            "same 18 tasks. Keep the same robust windows, target and pair definitions. For each window process "
            "a uniform five-frame subsample. Recheck with nine frames on pad disagreement over 32 px, boundary "
            "match or missing value. If the dense result is suspect or disagrees, query measured 27B on the "
            "original five images. Score the actual gate before computing any remaining shadow controls. "
            "Report matched pairs, error types, calls in the decision path and measured response times, "
            "excluding JPEG decode, history acquisition, reference controls and model startup."
        ),
    )


def frames_for(root, records, item):
    import h5py
    import cv2
    import numpy as np

    end = item["end"]
    interval = item["span"] // 8
    frames = []
    with h5py.File(root / records[item["file"]]["path"], "r") as h:
        pixels = h[f"vision/cam_{item['side']}_wrist/colors"]
        for n in range(9):
            data = np.frombuffer(pixels[end - (8 - n) * interval], dtype=np.uint8)
            img = cv2.imdecode(data, cv2.IMREAD_COLOR)
            if img is None:
                raise ValueError("Invalid RGB")
            img.setflags(write=False)
            frames.append(img)
    return frames


def ask(images):
    from run_wrist import packet, complete

    begin = monotonic_ns()
    body, hashes, features = packet(images, "27b", "measured")
    return dict(
        **complete(body, "27b"), images=hashes, features=features, started=begin
    )


def observation(frames):
    from motion import measure

    row = decide(frames, measure, ask)
    # Always conduct the two independent control measurements after the
    # answer has been fixed. Reuse the active request, never query twice.
    row["hashes"] = [sha256(f.tobytes()).hexdigest() for f in frames]
    if row["nine"] is None:
        row["nine"] = measure(frames)
    if row["request"] is None:
        row["request"] = ask(frames[::2])
    return row


def verify_pixels(row, frames):
    from motion import measure
    from run_wrist import packet, request_hash

    assert [sha256(f.tobytes()).hexdigest() for f in frames] == row["hashes"]
    q = row["request"]
    body, images, features = packet(frames[::2], "27b", "measured")
    assert q["request_sha256"] == request_hash(body)
    assert row["five"] == q["features"] == features and q["images"] == images
    assert row["nine"] == measure(frames)


def run(a):
    from run_wrist import verify, version
    import cv2

    cv2.setNumThreads(1)
    p, lock = read(a.protocol), read(a.lock)
    if p["version"] != version() or lock["design"] != lock_for(p):
        raise ValueError("Gate or measurement changed")
    if verify("27b", a.server) != p["version"]["profiles"]["27b"]:
        raise ValueError("Deployment mismatch")
    records = select(a.data, p["index"])
    panel = dict(protocol=p, records=records, windows=schedule(records))
    check_protocol(panel, "repeat", version(), True)
    meta = dict(lock=lock, panel=panel)
    out = a.out
    if a.resume:
        if (out / "done.json").exists() or read(out / "manifest.json") != meta:
            raise ValueError("Invalid resume")
        saved = sorted(out.glob("[0-9]*.json"))
        if saved != [out / f"{i:04}.json" for i in range(len(saved))]:
            raise ValueError("Need a contiguous prefix")
        n = len(list(out.glob("restart-*.json")))
        save(out / f"restart-{n:03}.json", [signature(f) for f in saved])
    else:
        out.mkdir(parents=True)
        save(out / "manifest.json", meta)
    calls = 0
    for i, item in enumerate(panel["windows"]):
        frames = frames_for(a.data, records, item)
        dest = out / f"{i:04}.json"
        if dest.exists():
            if not a.resume:
                raise ValueError("Unexpected existing trial")
            row = read(dest)
            verify_pixels(row, frames)
        else:
            row = observation(frames)
            save(dest, row)
        calls += row["route"] == "model"
        if i % 25 == 24:
            print(i + 1, "/", len(panel["windows"]), "active calls", calls, flush=True)
    if p["version"] != version() or lock["design"] != lock_for(p):
        raise ValueError("Source drift during run")
    save(out / "done.json", dict(n=len(panel["windows"]), calls=calls))
    print("Complete", len(panel["windows"]), calls, flush=True)


def controls(row):
    five, nine, q = row["five"], row["nine"], row["request"]
    for obs, n in ((five, 4), (nine, 8)):
        assert len(obs["samples"]) == n and reduce(obs["samples"]) == obs
        for m in obs["samples"]:
            assert all(
                type(m[k]) is int and abs(m[k]) <= 110 for k in ("left", "right")
            )
            assert len(m["confidence"]) == 2 and all(
                math.isfinite(x) and -1e-5 <= x <= 1.0001 for x in m["confidence"]
            )
    assert q["features"] == five and q["text"] in ("O", "C", "S")
    assert q["input_tokens"] > 0 and 0 < q["output_tokens"] <= 8
    assert len(row["hashes"]) == 9 and len(q["images"]) == 5
    for h in [*row["hashes"], *q["images"], q["request_sha256"]]:
        assert re.fullmatch("[0-9a-f]{64}", h)
    assert q["started"] <= q["sent"] <= q["first"] <= q["end"]
    assert row["start"] < row["end"]
    expected = "five"
    if suspect(five):
        expected = (
            "model"
            if suspect(nine) or opinion(nine) != opinion(five)
            else "dense_check"
        )
    assert row["route"] == expected
    if expected == "model":
        assert row["start"] <= q["started"] <= q["end"] <= row["end"]
    else:
        assert row["end"] <= q["started"]
    answer = q["text"] if expected == "model" else opinion(five)
    assert row["result"] == answer
    return dict(
        five=opinion(five),
        nine=opinion(nine),
        measured=q["text"],
        cascade=answer,
        reject="X" if expected == "model" else answer,
    )


def audit(study, folder=None):
    from collections import Counter

    panel, rows = study["panel"], study["rows"]
    p = panel["protocol"]
    assert study["lock"]["design"] == lock_for(p)
    check_protocol(panel, "repeat", p["version"], True)
    if folder:
        import cv2

        cv2.setNumThreads(1)
        assert select(folder, p["index"]) == panel["records"]
    for prefix in study["restarts"]:
        assert len(prefix) <= len(rows)
        for i, h in enumerate(prefix):
            assert (
                sha256(
                    (
                        json.dumps(rows[i], ensure_ascii=False, separators=(",", ":"))
                        + "\n"
                    ).encode()
                ).hexdigest()
                == h
            )
    output, previous, ends = [], 0, {}
    for item, row in zip(panel["windows"], rows, strict=True):
        output.append(controls(row))
        assert previous <= row["start"]
        previous = max(row["end"], row["request"]["end"])
        key = item["file"], item["side"], item["end"]
        last = [row["hashes"][-1], row["request"]["images"][-1]]
        assert ends.setdefault(key, last) == last
        if folder:
            verify_pixels(row, frames_for(folder, panel["records"], item))
    counts = Counter(r["route"] for r in rows)
    assert study["done"] == dict(n=len(rows), calls=counts["model"])
    modes = {key: summarize(panel, [b[key] for b in output]) for key in output[0]}

    def seen(r):
        return ms(r["end"] - r["start"])

    timing = {k: stats(seen(r) for r in rows if r["route"] == k) for k in counts}
    timing["cascade"] = stats(seen(r) for r in rows)
    timing["measured"] = stats(
        ms(r["request"]["end"] - r["request"]["started"]) for r in rows
    )
    return dict(counts=dict(counts), scores=modes, timing_ms=timing)


def package(a):
    root = a.pack_root
    meta = read(root / "manifest.json")
    result = dict(
        **meta,
        done=read(root / "done.json"),
        restarts=[read(p) for p in sorted(root.glob("restart-*.json"))],
        rows=[
            read(root / f"{i:04}.json") for i in range(len(meta["panel"]["windows"]))
        ],
    )
    audit(result)
    a.report.mkdir(parents=True)
    save(a.report / "protocol-repeat.json", meta["panel"]["protocol"])
    save(a.report / "lock.json", meta["lock"])
    path = a.report / ARCHIVE
    with lzma.open(path, "xt", encoding="utf8") as f:
        json.dump(result, f, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    path.with_suffix(".xz.sha256").write_text(f"{signature(path)}  {ARCHIVE}\n")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--register", action="store_true")
    ap.add_argument("--protocol", type=Path)
    ap.add_argument("--lock", type=Path)
    ap.add_argument("--data", type=Path)
    ap.add_argument("--server", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--pack-root", type=Path)
    ap.add_argument("--report", type=Path, default=REPORT)
    a = ap.parse_args()
    if a.register:
        save(
            a.out,
            dict(
                when=datetime.now(timezone.utc).isoformat(),
                design=lock_for(read(a.protocol)),
            ),
        )
        return
    if a.server:
        run(a)
        return
    if a.pack_root:
        package(a)
    path = a.report / ARCHIVE
    assert signature(path) == path.with_suffix(".xz.sha256").read_text().split()[0]
    with lzma.open(path, "rt", encoding="utf8") as f:
        study = json.load(f)
    assert study["lock"] == read(a.report / "lock.json")
    assert study["panel"]["protocol"] == read(a.report / "protocol-repeat.json")
    result = audit(study, a.data)
    summary = a.report / "summary.json"
    if a.pack_root:
        save(summary, result)
    assert result == read(summary)
    for key, score in result["scores"].items():
        print(
            key, score["both"], "/", score["pairs"], score["correct"], "/", score["n"]
        )
    print(result["counts"], result["timing_ms"])


if __name__ == "__main__":
    main()
