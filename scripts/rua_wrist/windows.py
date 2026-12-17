"""Offline benchmark design. Robot state in this module is never supplied to inference."""

from pathlib import Path
from hashlib import sha256
import json
import re

REVISION = "7289160159f99f9a65d3dc56921b053e14676326"
DATASET = "RoboDojo-Benchmark/RoboDojo"
URL = f"https://huggingface.co/datasets/{DATASET}/resolve/{REVISION}/"
DEV = ("cap_pen", "cover_blocks", "stack_bowls")
DIRECTIONS = ("C", "O")
LONG = 48
MAX_LAG = 12
SHORT = 8
N_VIEWS = 5
MOTION = 0.15
QUIET = 0.02
LIMIT = 3


def signature(file):
    h = sha256()
    with Path(file).open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def content_hash(obj):
    return sha256(
        json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def files(manifest, split):
    if manifest["sha"] != REVISION or manifest["id"] != DATASET:
        raise ValueError("Expected the recorded public RoboDojo revision")
    if split not in ("dev", "unseen", "repeat"):
        raise ValueError("Unknown split")
    episode = 37 if split == "repeat" else 0
    chosen = []
    for row in manifest["siblings"]:
        rel = row["rfilename"]
        match = re.fullmatch(
            r"data/RoboDojo_real/(\w+)/(piper|arx_x5|piper_x)/data/episode_(\d{7})\.hdf5",
            rel,
        )
        if not match or int(match[3]) != episode:
            continue
        task, robot = (match[1], match[2])
        if split != "repeat" and ((task in DEV) != (split == "dev")):
            continue
        assert row["size"] == row["lfs"]["size"]
        chosen.append(
            dict(
                task=task,
                robot=robot,
                path=rel,
                bytes=row["size"],
                sha256=row["lfs"]["sha256"],
            )
        )
    result = sorted(chosen, key=lambda row: row["task"])
    expected = {"dev": 3, "unseen": 15, "repeat": 18}[split]
    if len(set(r["task"] for r in result)) != len(result) or len(result) != expected:
        raise ValueError("Missing or duplicate demonstration")
    return dict(
        source=DATASET,
        revision=REVISION,
        episode=episode,
        split=split,
        recordings=result,
    )


def changes(raw):
    """Select natural histories with an identical last frame and distinct directions.

    Scan the signed channel only. A transition must have settled by the start
    of the short window. Prefer larger unambiguous changes and space pairs
    at least one full long history apart, separately for the two cameras.
    """
    xs = [float(x) for x in raw]
    pool = []
    for end in range(LONG + MAX_LAG, len(xs)):
        start = end - LONG
        part = xs[start : end + 1]
        delta = part[-1] - part[0]
        tail = part[-(SHORT + 1 + MAX_LAG) :]
        if abs(delta) < MOTION or max(tail) - min(tail) > QUIET:
            continue
        # Reject oscillatory motion where net change conceals a reversal.
        if max(part) - min(part) > abs(delta) + 0.04:
            continue
        # Never pick the offset that fits a prediction. Require the direction
        # and amplitude of the event at *every* admissible alignment.
        sign = 1 if delta > 0 else -1
        margin = min(
            (xs[end - lag] - xs[start - lag]) * sign for lag in range(MAX_LAG + 1)
        )
        if margin < MOTION:
            continue
        pool.append((-margin, end, "O" if delta > 0 else "C"))
    keep = {}
    for _, end, code in sorted(pool):
        if list(keep.values()).count(code) >= LIMIT or any(
            abs(end - v) <= LONG for v in keep
        ):
            continue
        keep[end] = code
    return sorted(keep.items())


def indices(end, span):
    assert span in (SHORT, LONG) and end >= span
    step = span // (N_VIEWS - 1)
    return list(range(end - span, end + 1, step))


def validate(row, root):
    rel = row["path"]
    if not re.fullmatch(
        r"data/RoboDojo_real/\w+/(piper|piper_x|arx_x5)/data/episode_\d{7}\.hdf5", rel
    ):
        raise ValueError("Unsupported recording path")
    path = root / rel
    if path.stat().st_size != row["bytes"] or signature(path) != row["sha256"]:
        raise ValueError("Recording digest mismatch")
    return path


def select(folder, index):
    """Read measured aperture only. No action commands or poses are needed."""
    import h5py
    import numpy as np

    files = []
    for row in index["recordings"]:
        path = validate(row, folder)
        channels = {}
        with h5py.File(path, "r") as h:
            for side in ("left", "right"):
                values = h[f"state/{side}_ee_joint_states"][:]
                pixels = h[f"vision/cam_{side}_wrist/colors"]
                if values.shape != (len(pixels), 1) or not np.isfinite(values).all():
                    raise ValueError("Unmatched camera and aperture records")
                channels[side] = values[:, 0].tolist()
        files.append(dict(**row, states=channels))
    return files


def schedule(traces):
    tasks = []
    for i, row in enumerate(traces):
        for side, xs in sorted(row["states"].items()):
            for end, code in changes(xs):
                # Order the data independently of the class and use the
                # original presentation order within each visual query.
                for span in (SHORT, LONG):
                    tasks.append(
                        dict(
                            file=i,
                            side=side,
                            end=end,
                            span=span,
                            target=code if span == LONG else "S",
                        )
                    )
    return sorted(
        tasks,
        key=lambda t: content_hash([t[k] for k in ("file", "side", "end", "span")]),
    )
