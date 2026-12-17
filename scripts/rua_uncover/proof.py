"""Release checks on public observations. The environment still scores activation."""

from math import dist, isfinite


def exposed(views):
    """The cap must be visible around the tip as the tip covers and leaves it."""
    if len(views) != 3 or any(v is None for v in views):
        return False
    if any(
        not isfinite(v[k]) or not 0 <= v[k] <= 1
        for v in views
        for k in ("core", "surround")
    ):
        return False
    before, loaded, lifted = views
    clear = min(before["core"], lifted["core"])
    return (
        min(v["surround"] for v in views) >= 0.78
        and clear >= 0.85
        and clear - loaded["core"] >= 0.15
    )


def same_control(before, after, rim):
    return (
        rim["status"] == "visible"
        and rim["pixels"] >= 0.66 * before["area"]
        and dist(rim["median"], before["centre"]) <= 0.16 * min(before["box"][2:])
        and dist(before["xy"], after["xy"]) < 0.006
        and abs(before["diameter"] - after["diameter"]) < 0.008
        and abs((before["hue"] - after["hue"] + 90) % 180 - 90) < 10
    )
