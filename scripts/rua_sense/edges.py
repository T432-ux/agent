"""A second, independent edge measurement when the short-baseline edge is missing."""

import numpy as np
from rua_dojo.arm import PAD, sensors
from rua_forms.ridge import Line
from rua_parallax.optics import wrist


def wide(rgb, uv, scale, gap):
    """Fit a near-horizontal line in a projected strip, allowing real tilt."""
    x, y = map(round, uv)
    half = round(0.29 * scale)
    a, b = round(y - 0.82 * scale), round(y - 0.45 * scale)
    if (
        half < 12
        or x - half < 0
        or x + half >= 640
        or a < gap
        or b + gap > 480
        or b <= a
    ):
        return None
    patch = rgb[a - gap : b + gap, x - half : x + half + 1].astype(np.float32)
    u = np.arange(-half, half + 1)
    high, low = patch[2 * gap :], patch[: -2 * gap]
    strength = abs(high - low).max(2) / np.maximum(80, np.maximum(high, low).max(2))
    v = a + strength.argmax(0)
    ok = strength.max(0) >= 0.18
    if ok.mean() < 0.78:
        return None
    # Search slopes across a wider range than the acceptance criterion:
    # a strongly tilted object must remain detectable as such.
    theta = np.arange(-0.36, 0.365, 0.01)
    middle = v[ok] - theta[:, None] * u[ok]
    top = np.median(middle, axis=1)
    residual = abs(middle - top[:, None])
    j = np.argmin(np.percentile(residual, 70, axis=1))
    good = ok & (abs(v - top[j] - theta[j] * u) < 2.6)
    if good.mean() < 0.76 or np.ptp(u[good]) < 1.6 * half:
        return None
    slope, level = np.polyfit(u[good], v[good], 1)
    return Line(
        round(float(level), 4),
        round(float(slope), 6),
        round(float(good.mean()), 5),
        round(float(scale), 4),
    )


def consensus(rgb, uv, scale):
    first = wide(rgb, uv, scale, 3)
    second = wide(rgb, uv, scale, 4)
    if first is None or second is None:
        return None
    if abs(first.top - second.top) > 2.5 or abs(first.slope - second.slope) > 0.035:
        return None
    return max((first, second), key=lambda line: abs(line.slope))


def additional(obs, leg):
    side = leg.arm.side
    state = obs["state"]
    _, pos, rot = sensors(state, side)
    centre = pos + PAD * rot[:, 0]
    camera = wrist(state, side)
    scale = (
        leg.source.width
        * camera.focal
        / float((centre - camera.eye) @ camera.basis[:, 2])
    )
    image = obs["vision"]["cam_" + side + "_wrist"]["color"]
    return consensus(image, camera.project(centre), scale)
