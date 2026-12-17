"""Causal per-camera motion estimates. Time all incoming frames, not just selected endpoints."""

import argparse
from collections import Counter, deque
import json
import lzma
from pathlib import Path
from time import monotonic_ns

from rua_wrist_gate import (
    ARCHIVE,
    REPORT,
    audit,
    signature,
    select,
    stats,
    ms,
    controls,
)
from verify_rua_wrist import summarize, content_hash
from windows import SHORT, LONG, QUIET, MOTION, MAX_LAG
from gaps import opinion, reduce

STRIDES = (SHORT // 8, LONG // 8)
LOG = "rolling.json.xz"


class RollingPads:
    """One RGB stream per instance. No aperture channel or instructions."""

    def __init__(self, extract=None, offset=None):
        if extract is None or offset is None:
            from motion import pads, estimate

            extract, offset = pads, estimate
        self.extract, self.offset = extract, offset
        self.reset()

    def reset(self):
        self.frames = deque(maxlen=max(STRIDES))
        self.edges = {step: deque(maxlen=step * 8) for step in STRIDES}
        self.index = None

    def update(self, index, image):
        if self.index is not None and index != self.index + 1:
            self.reset()
        self.index = index
        patch = self.extract(image)
        out = []
        for step in STRIDES:
            q = self.edges[step]
            result = None
            if len(self.frames) >= step:
                q.append(self.offset(self.frames[-step], patch))
                # At time t use the eight displacements ending at t, t-s, ... t-7s.
                if len(q) >= 1 + step * 7:
                    result = reduce([q[-1 - j * step] for j in range(7, -1, -1)])
            out.append(result)
        self.frames.append(patch)
        return out


def scan(path, side):
    """Run an entire recorded camera. Hash the bytes and both histories at every step."""
    import cv2
    import h5py
    import numpy as np

    tracker = RollingPads()
    log = []
    with h5py.File(path, "r") as f:
        data = f["vision/cam_" + side + "_wrist/colors"]
        for i, buf in enumerate(data):
            start = monotonic_ns()
            image = cv2.imdecode(np.frombuffer(buf, dtype=np.uint8), cv2.IMREAD_COLOR)
            if image is None:
                raise ValueError("Invalid camera frame")
            ready = monotonic_ns()
            traces = tracker.update(i, image)
            votes = "".join(opinion(t) if t else "-" for t in traces)
            end = monotonic_ns()
            log.append([votes, end - ready, ready - start, content_hash(traces)])
    return log


def label(values, tick, span):
    """Diagnostic for overlapping windows outside the selected pairs, evaluated after inference."""
    if tick < span + MAX_LAG:
        return None
    ext = values[tick - span - MAX_LAG : tick + 1]
    if max(ext) - min(ext) <= QUIET:
        return "S"
    delta = [values[tick - i] - values[tick - i - span] for i in range(MAX_LAG + 1)]
    if min(delta) >= MOTION:
        return "O"
    if max(delta) <= -MOTION:
        return "C"
    return None


def comparison(archive, logs):
    """Verify complete coverage and equivalence to random access nine-view processing."""
    panel = archive["panel"]
    entries = panel["records"]
    assert set(logs) == {
        f"{i}-{side}" for i in range(len(entries)) for side in ("left", "right")
    }
    totals = {s: Counter() for s in (SHORT, LONG)}
    measured, decoded, cycle = [], [], []
    for i, record in enumerate(entries):
        for side, values in record["states"].items():
            data = logs[f"{i}-{side}"]
            assert len(values) == len(data)
            for tick, (votes, compute, decode, h) in enumerate(data):
                assert len(votes) == 2 and len(h) == 64
                assert (
                    type(compute) is int
                    and compute > 0
                    and type(decode) is int
                    and decode > 0
                )
                if tick >= LONG:
                    measured.append(ms(compute))
                    decoded.append(ms(decode))
                    cycle.append(ms(compute + decode))
                for j, span in enumerate((SHORT, LONG)):
                    assert votes[j] in ("OCSX" if tick >= span else "-")
                    target = label(values, tick, span)
                    if target:
                        totals[span][target + votes[j]] += 1
    votes = []
    correct = {}
    for w, row in zip(panel["windows"], archive["rows"], strict=True):
        key = (w["file"], w["side"], w["end"])
        final = logs[f"{key[0]}-{key[1]}"][key[2]]
        j = (SHORT, LONG).index(w["span"])
        result = final[0][j]
        assert result == opinion(row["nine"])
        votes.append(result)
        group = correct.setdefault(key, {"traces": [None, None], "predictions": {}})
        group["traces"][j] = row["nine"]
        for mode, value in controls(row).items():
            group["predictions"].setdefault(mode, []).append(value == w["target"])
    matched = {m: Counter() for m in ("five", "measured", "nine")}
    for (i, side, t), g in correct.items():
        assert None not in g["traces"]
        assert logs[f"{i}-{side}"][t][3] == content_hash(g["traces"])
        y = g["predictions"]
        for m, count in matched.items():
            count[
                ("both" if all(y["cascade"]) else "other_only")
                if all(y[m])
                else ("cascade_only" if all(y["cascade"]) else "neither")
            ] += 1
    return dict(
        frames=sum(map(len, logs.values())),
        post_warmup=len(measured),
        compute_ms=stats(measured),
        input_ms=stats(decoded),
        combined_ms=stats(cycle),
        correct=summarize(panel, votes),
        pairs_against_gate=matched,
        all_windows={str(k): dict(v) for k, v in totals.items()},
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data", type=Path)
    ap.add_argument("--source", type=Path, default=REPORT)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--record", action="store_true")
    a = ap.parse_args()
    src = a.source / ARCHIVE
    assert signature(src) == src.with_suffix(".xz.sha256").read_text().split()[0]
    with lzma.open(src, "rt") as f:
        old = json.load(f)
    audit(old)
    version = dict(cascade=signature(src), method=signature(Path(__file__)))
    out = a.report
    dest = out / LOG
    if a.record:
        if not a.data:
            ap.error("Recording requires --data")
        out.mkdir(exist_ok=True, parents=True)
        logs = {}
    else:
        assert signature(dest) == dest.with_suffix(".xz.sha256").read_text().split()[0]
        with lzma.open(dest, "rt") as f:
            record = json.load(f)
        assert record["version"] == version
        logs = record["streams"]
    if a.data:
        import cv2

        cv2.setNumThreads(1)
        panel = old["panel"]
        assert panel["records"] == select(a.data, panel["protocol"]["index"])
        for i, r in enumerate(panel["records"]):
            for side in ("left", "right"):
                h = f"{i}-{side}"
                data = scan(a.data / r["path"], side)
                if a.record:
                    logs[h] = data
                else:
                    assert [q[::3] for q in data] == [q[::3] for q in logs[h]]
                print(h, r["task"], len(data), flush=True)
    report = comparison(old, logs)
    if a.record:
        with lzma.open(dest, "xt", preset=4) as f:
            json.dump(
                dict(version=version, streams=logs),
                f,
                separators=(",", ":"),
                allow_nan=False,
            )
        dest.with_suffix(".xz.sha256").write_text(f"{signature(dest)}  {LOG}\n")
        with (out / "rolling.json").open("x") as f:
            json.dump(report, f, indent=2, allow_nan=False)
            f.write("\n")
    assert report == json.loads((out / "rolling.json").read_bytes())
    print(
        report["frames"],
        report["correct"]["both"],
        report["compute_ms"],
        report["combined_ms"],
    )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    main()
