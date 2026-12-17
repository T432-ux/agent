"""The X5 scalar position controls both slides, including a closure offset."""

import math

CLOSED = -0.010
OPEN = 0.044
INNER = 0.000402
PAD_HALF_WIDTH = 0.0015


def scalar(offset):
    """Translate a nonnegative, physically reachable slide displacement in metres."""
    if not 0.0 <= offset <= OPEN or not math.isfinite(offset):
        raise ValueError("Requested finger displacement is out of range")
    return (offset - CLOSED) / (OPEN - CLOSED)


def opening(value):
    if not 0 <= value <= 1:
        raise ValueError("Invalid scalar")
    return 2 * (INNER + max(0.0, CLOSED + value * (OPEN - CLOSED)))
