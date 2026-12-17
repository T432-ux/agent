"""Re-check a previous RGB proposal in a later frame after the arms move."""

from math import pi, radians

import numpy as np

from rua_dojo.arm import Blocked, TABLE, wrap
from rua_surface import outline, tracking
from .extra import overlaps


def remeasure(rgb, field, prior):
    try:
        measurement = tracking.fresh(rgb, prior, travel=0.005)
    except Blocked:
        return None
    # fresh() preserves the old colour and width by design. Estimate size
    # and re-read colour from current pixels instead of copying the prior.
    poses = np.array([[*measurement.xy, measurement.width, measurement.yaw]])
    for span in (2, 2, 1):
        outline.align(field, poses, TABLE, span)
    q, coverage = outline.rate(field, poses, TABLE)
    x, y, width, yaw = poses[0]
    if not (
        q[0] >= 0.61
        and coverage[0] >= 0.79
        and abs(x) <= 0.45
        and abs(y) <= 0.26
        and 0.021 <= width <= 0.079
        and abs(width - prior.width) <= 0.004
        and abs(wrap(yaw - prior.yaw, pi / 2)) <= radians(8)
        and np.linalg.norm(poses[0, :2] - prior.xy) <= 0.005
    ):
        return None
    try:
        obj = outline.patch(rgb, poses[0], TABLE, q[0])
    except Blocked:
        return None
    if tracking.agrees(prior, obj):
        return obj, float(coverage[0])
    return None


def supplement(rgb, known, previous):
    field, _ = outline.image_fields(rgb)
    new = []
    for k, prior in previous.items():
        if any(overlaps(prior, p) for p in known.values()):
            continue
        proposal = remeasure(rgb, field, prior)
        if proposal is not None and not any(
            overlaps(proposal[0], p) for p in known.values()
        ):
            new.append((k, *proposal))
    found, proof = dict(known), {}
    if tuple(known) != tuple(chr(65 + i) for i in range(len(known))) or len(found) > 12:
        raise Blocked("Unexpected label set")
    for k, p, coverage in new:
        if any(k != j and overlaps(p, other) for j, other, _ in new):
            continue
        if len(found) >= 12:
            raise Blocked("Too many competing measurements")
        label = chr(65 + len(found))
        found[label] = p
        proof[label] = (k, coverage)
    return found, proof
