"""Decide if a new grasp proposal exists before reading any task or model reply."""

from catalog import observe
from controller import MEASUREMENT_FAILURES
from rua_observe.current import Exposure
from servo import Refusal
from .surfaces import extend


def scan(fine, coarse, hand):
    detailed, small = Exposure(fine), Exposure(coarse)
    try:
        regular = observe(detailed, hand)
        enriched, new, view = extend(detailed, small, hand, regular)
    except ValueError as err:
        if not isinstance(err, Refusal) and str(err) not in MEASUREMENT_FAILURES:
            raise
        return dict(reason=str(err), extra={}), None
    event = dict(
        reason=None,
        scene=regular.dump(),
        extra={k: item.describe(regular.table) for k, item in new.items()},
    )
    return event, (regular, enriched, new, view)


def inputs(photo, state):
    hi = photo("initial")
    lo = photo("survey")
    hand = state()
    event, bundle = scan(hi, lo, hand)
    return (
        dict(
            hi=hi.fingerprint,
            lo=lo.fingerprint,
            hand=hand.tolist(),
            step=hi.step,
            event=event,
        ),
        bundle,
        hi,
    )
