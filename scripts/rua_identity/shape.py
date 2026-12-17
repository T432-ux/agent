"""Require compatible dimensions independently of the displacement of a support."""

import math


def height_budget(reference):
    # One residual pixel can represent several millimetres vertically in
    # an oblique camera. For a vertical edge, dv/dz = f*(y-y_eye)/Z^2.
    # Use the table depth as a conservative bound for higher levels.
    if reference["residual"] < 0.68:
        return 0.007
    lateral = reference["xy"][1] + 0.41
    depth = lateral * 0.5 + math.cos(math.pi / 6) * (1.308 - 0.765)
    focal = 640 * 10.0 / 22.212
    return 0.007 + min(0.004, reference["residual"] * depth**2 / (focal * lateral))


def valid(p):
    fields = [p[k] for k in ("width", "height", "hue", "residual")]
    xy = p["xy"]
    return (
        len(xy) == 2
        and all(math.isfinite(v) for v in (*fields, *xy))
        and abs(xy[0]) <= 0.46
        and abs(xy[1]) <= 0.26
        and 0 < p["width"] <= 0.105
        and 0 < p["height"] <= 0.105
        and 0 <= p["residual"]
        and 0 <= p["hue"] < 180
    )


def check(previous, current, history=()):
    """Only an established transfer can carry width/height across positions.

    Current position is compared with the most recent sighting. Older
    views are observations of this particular support before/after placement.
    """
    series = [previous, *history]
    if not all(valid(p) for p in [current, *series]):
        return {"reason": "Invalid geometry"}
    if any(abs((current["hue"] - p["hue"] + 90) % 180 - 90) >= 11 for p in series):
        return {"reason": "Support colour changed"}
    index = min(range(len(series)), key=lambda i: series[i]["residual"])
    reference = series[index]
    w = abs(reference["width"] - current["width"])
    h = abs(reference["height"] - current["height"])
    d = math.dist(previous["xy"], current["xy"])
    tolerance = height_budget(reference)
    reason = None
    if max(current["residual"], reference["residual"]) > 1.45:
        reason = "Unreliable shape reference"
    elif d > 0.030:
        reason = "Landing surface displaced too far"
    elif w > 0.006:
        reason = "Support width changed"
    elif h > tolerance:
        reason = "Support height changed"
    return dict(
        reason=reason,
        reference=index,
        displacement=d,
        width_error=w,
        height_error=h,
        height_limit=tolerance,
    )
