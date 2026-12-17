"""Independent image measurement for the X5 lateral contact studies only.

Use interior edges at a fixed row band near the two distal tips. The scale
comes from static hand and camera calibration. Do not use observed commands,
object locations, task files or scores to extract the pixel counts.
"""

from hashlib import sha256
from math import pi, sin, cos
from statistics import median

PHASES = ("above", "lower", "slide", "settle", "separate", "rise", "reveal")
ROWS = range(259, 264)


def mm_per_pixel(y):
    # ARX.usd link6 to the wrist housing, the documented D435 mounting
    # transform, and the distal X plane in the published finger mesh.
    f = 640 * 13.0 / 20.955
    lens_x = 0.0845 + 0.001 * sin(0.3491)
    theta = 0.3491 - 80 * pi / 180
    ray_x = -sin(theta) - cos(theta) * (y + 0.5 - 240) / f
    return 1000 * (0.15757 - lens_x) / (f * ray_x)


def sample(rgb):
    import numpy as np

    if rgb.dtype != np.uint8 or rgb.shape != (480, 640, 3):
        raise ValueError("Unexpected wrist frame")
    dark = rgb.max(axis=2) < 37
    result = []
    for y in ROWS:
        x = np.flatnonzero(dark[y])
        left = x[(x < 320) & (x > 85)]
        right = x[(x >= 320) & (x < 555)]
        if min(len(left), len(right)) < 4:
            continue
        if abs((left.max() + right.min()) / 2 - 319.5) > 4:
            continue
        width = int(right.min() - left.max() - 1)
        if 5 <= width <= 320:
            result.append([y, width])
    return result


def value(pairs):
    assert [y for y, _ in pairs] == sorted(set(y for y, _ in pairs))
    assert all(y in ROWS and type(n) is int and 5 <= n <= 320 for y, n in pairs)
    if len(pairs) < 3:
        return None
    return {
        "pixels": median(n for _, n in pairs),
        "mm": round(median(n * mm_per_pixel(y) for y, n in pairs), 4),
    }


def observations(rows, folder=None):
    side = None
    calls = []
    for r in rows:
        for e in r["events"]:
            if e["event"] == "propose":
                side = e["side"]
        if side is None or r["phase"] not in PHASES or not r["saved"]:
            continue
        key = f"cam_{side}_wrist"
        item = dict(tick=r["tick"], camera=key, sha256=r["images"][key])
        if folder is not None:
            import numpy as np

            with np.load(folder / f"rgb-{r['tick']:04d}.npz", allow_pickle=False) as f:
                frame = f[key]
            assert sha256(frame.tobytes()).hexdigest() == item["sha256"]
            item["pairs"] = sample(frame)
        calls.append(item)
    return calls


def inspect(rows, calls):
    expected = observations(rows)
    samples = []
    for ref, raw in zip(expected, calls, strict=True):
        assert raw == ref | {"pairs": raw["pairs"]}
        measured = value(raw["pairs"])
        if measured:
            samples.append(measured)
    return dict(
        saved=len(calls),
        usable=len(samples),
        px=median(x["pixels"] for x in samples) if samples else None,
        mm=median(x["mm"] for x in samples) if samples else None,
    )
