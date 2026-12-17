"""A learned travel bound can restrict a later contact, never extend it."""

from statistics import median


def bound(history):
    return max(0.011, median(history) - 0.0022) if history else 0.011


def demand(height, floor, steady):
    # Approach quickly in the clear. Reduce speed and load near a possible stop.
    delta = 0.0022 if steady else 0.0035 if height <= 0.047 else 0.008
    return max(floor, height - delta)


def sense(before, requested, measured, limit):
    loaded = measured - requested >= 0.00135 and measured > 0.01235
    return before - measured < 0.001 and (loaded or requested == limit), loaded


def visible_release(low, high):
    # Require the upper boundary to be revealed after every lift.
    if low["status"] != "visible" or high["status"] != "visible":
        return False
    return (
        high["edges"][2] <= low["edges"][2] - 2
        and high["pixels"] >= 1.06 * low["pixels"]
    )
