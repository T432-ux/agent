"""Independent spatial coverage check for uncertain source removal.

A high part of a robot can project into the same XY region as the object,
even if the floor beneath it is also visible along other camera rays. Count
actual visible support cells instead of assuming a high return erases them.
"""

import math

import numpy as np

from rua_witness import warranted, coverage
from sensing import deposition_evidence

CELL = 0.004


def observe(frame, table, piece):
    """Count cells with real returns. Never interpolate over an occlusion."""
    xyz = frame.points()
    c, s = math.cos(piece.yaw), math.sin(piece.yaw)
    local = (xyz[..., :2] - piece.xy) @ np.array([[c, -s], [s, c]])
    extent = 0.46 * np.array([piece.length, piece.width])
    if not (np.isfinite(extent).all() and np.all(extent > 0)):
        raise ValueError("No measured footprint")
    dimensions = np.ceil(2 * extent / CELL).astype(int)
    inside = (np.abs(local) < extent).all(axis=-1)
    cell = np.floor((local[inside] + extent) / (2 * extent) * dimensions).astype(int)
    cell = np.clip(cell, 0, dimensions - 1)
    height = xyz[inside][:, 2] - table
    if not np.isfinite(height).all():
        raise ValueError("Non-finite optical height")
    support = np.abs(height) < 0.006
    occupied = (height >= 0.006) & (height <= max(piece.top - table + 0.08, 0.25))

    def count(mask):
        return len(np.unique(cell[mask], axis=0))

    return dict(
        step=int(frame.step),
        cells=int(dimensions.prod()),
        support=count(support),
        occupied=count(occupied),
        below=count(height <= -0.006),
        high=count(~support & ~occupied & (height > 0)),
    )


def visibly_empty(count):
    return bool(
        count["cells"] >= 20
        and count["support"] == count["cells"]
        and not count["occupied"]
        and not count["below"]
    )


def witness(before, after, source, dest, empty, full):
    base = deposition_evidence(before, after, source, dest, empty, full)
    pixels = coverage(before, after, source)
    start = observe(before.frame, before.table, source)
    end = observe(after.frame, before.table, source)
    return dict(
        original=base,
        pixels=pixels,
        start=start,
        end=end,
        extra=bool(
            warranted(base, pixels)
            and start["occupied"] >= 20
            and not visibly_empty(start)
            and visibly_empty(end)
        ),
    )
