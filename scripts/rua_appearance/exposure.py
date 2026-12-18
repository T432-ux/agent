"""Compare a fixed jaw-centred crop and three separate silhouette bands."""

import numpy as np


def features(rgb, offset=(0, 0)):
    if rgb.shape != (480, 640, 3) or rgb.dtype != np.uint8:
        raise ValueError("Expected calibrated X5 wrist RGB")
    # Only offset the sample coordinates in diagnostics. No interpolation.
    dx, dy = offset
    if abs(dx) > 24 or abs(dy) > 24:
        raise ValueError("Outside the diagnostic window")
    view = rgb.astype(np.int16)

    def band(y0, y1, x0, x1, axis):
        by = 2 if axis == 0 else 0
        bx = 2 if axis == 1 else 0
        y0, y1 = y0 + dy, y1 + dy
        x0, x1 = x0 + dx, x1 + dx
        grad = np.abs(
            view[y0 + by : y1 + by, x0 + bx : x1 + bx]
            - view[y0 - by : y1 - by, x0 - bx : x1 - bx]
        ).max(axis=2)
        return grad.argmax(axis=axis), grad.max(axis=axis)

    core = view[202 + dy : 426 + dy, 220 + dx : 420 + dx]
    return core.reshape(4, 56, 4, 50, 3), (
        band(160, 250, 255, 385, 0),
        band(296, 386, 140, 260, 1),
        band(296, 386, 380, 500, 1),
    )


def compare(reference, sample):
    before, a = reference
    current, b = sample
    difference = current - before
    # Subtract only a bounded common brightness change within each patch.
    shift = np.clip(np.median(difference, axis=(1, 3, 4), keepdims=True), -20, 20)
    raw = np.abs(difference).mean(axis=4)
    adjusted = np.abs(difference - shift).mean(axis=4)
    p50, p80 = map(float, np.percentile(raw, (50, 80)))
    matches = np.median(raw, axis=(1, 3)) <= 22
    stable = np.median(adjusted, axis=(1, 3)) <= 22
    unchanged = p50 <= 16 and p80 <= 32
    support = [
        float(np.mean((m >= 45) & (n >= 45) & (np.abs(j - k) <= 6)))
        for (j, m), (k, n) in zip(a, b, strict=True)
    ]
    return dict(
        raw=bool(unchanged and matches.sum() >= 13),
        adjusted=bool(unchanged and stable.sum() >= 13),
        silhouette=bool(min(support) >= 0.7),
        patches=int(matches.sum()),
        corrected=int(stable.sum()),
        top=round(support[0], 4),
        left=round(support[1], 4),
        right=round(support[2], 4),
        failed_tiles="|".join(str(int(i)) for i in np.flatnonzero(~matches)),
    )
