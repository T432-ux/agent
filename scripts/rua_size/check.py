"""A veto for coherent changes in all three dimensions of a rigid support.

The proposal model assumes a square footprint. Its two lateral axes share
one width estimate. Do not turn this extra check into an acceptance rule.
"""

from rua_identity.shape import check

LIMIT = 0.0025


def screen(previous, current, history=()):
    history = tuple(history)
    prior = check(previous, current, history)
    decision = dict(prior=prior, reason=prior["reason"])
    if prior["reason"] is not None:
        return decision
    ref = (previous, *history)[prior["reference"]]
    dw = current["width"] - ref["width"]
    dh = current["height"] - ref["height"]
    change = (2 * dw + dh) / 3
    decision.update(width_delta=dw, height_delta=dh, average_delta=change)
    if dw * dh > 0 and abs(change) > LIMIT:
        decision["reason"] = "Coherent dimension change"
    return decision
