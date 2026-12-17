"""Tie a clipped region during an edit to two separately measured full views."""

import math
from rua_dojo.readout import swatch


def unique(surface):
    mapping = {swatch(v["hue"]): v for v in surface.values()}
    return mapping if len(mapping) == len(surface) else {}


def agrees(a, b):
    return (
        math.dist(a["xy"], b["xy"]) <= 0.015
        and abs(a["width"] - b["width"]) <= 0.013
        and abs(a["height"] - b["height"]) <= 0.015
    )


def inside(piece, full):
    a, b, w, h = piece["box"]
    x, y, u, v = full["box"]
    return (
        a >= x - 2
        and b >= y - 2
        and a + w <= x + u + 2
        and b + h <= y + v + 2
        and 30 <= piece["pixels"] <= 0.45 * full["pixels"]
        and piece["width"] <= 0.72 * full["width"]
        and abs((piece["hue"] - full["hue"] + 90) % 180 - 90) <= 9
    )


def reconcile(reply, fresh):
    """Use the proposal's identities. Only fresh measurements may drive actions."""
    if reply.get("remembered") or not reply.get("proposal"):
        return None
    current = reply["current"]
    if current != reply["measurements"] or len(current) < 3:
        return None
    old, now, new = map(unique, (reply["prior"], current, fresh))
    if not old or old.keys() != now.keys() or old.keys() != new.keys():
        return None
    patched = {}
    for k, middle in current.items():
        name = swatch(middle["hue"])
        first, last = old[name], new[name]
        if not agrees(first, last):
            return None
        if agrees(first, middle) and agrees(middle, last):
            continue
        if (
            math.dist(first["xy"], last["xy"]) > 0.005
            or abs(first["width"] - last["width"]) > 0.004
            or abs(first["height"] - last["height"]) > 0.004
            or not inside(middle, first)
            or not inside(middle, last)
        ):
            return None
        # Replace only the evidence used for identity matching. The action
        # will still be computed from the full image at the actual dispatch.
        patched[k] = first
    if len(patched) != 1 or not patched.keys() <= set(reply["proposal"]["refs"]):
        return None
    return patched
