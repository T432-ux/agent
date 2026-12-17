"""After a completed motion, request an extra view only when a high surface obscures the pickup.

Consumes camera frames and public measurements. It never requests another
motion and cannot clear a conflicting observation at the object's height.
"""

from dataclasses import replace
import math

import numpy as np

from sensing import deposition_evidence


def coverage(before, after, source):
    cloud = after.frame.points()
    c, s = math.cos(source.yaw), math.sin(source.yaw)
    local = (cloud[:, :, :2] - source.xy) @ np.array([[c, -s], [s, c]])
    core = np.all(
        np.abs(local) < 0.46 * np.array([source.length, source.width]), axis=2
    )
    h = cloud[core][:, 2] - before.table
    top = max(source.top - before.table + 0.08, 0.25)
    return dict(
        total=len(h),
        support=int((np.abs(h) < 0.006).sum()),
        high=int((h > top).sum()),
    )


def warranted(front, counts):
    if front["supported"] or front.get("source_cleared", True):
        return False
    if front.get("matched_wrist_cells", 0) < 40 or front.get("raised_cells", 0) < 14:
        return False
    if (front.get("source_footprint_pixels"), front.get("visible_support_pixels")) != (
        counts["total"],
        counts["support"],
    ):
        return False
    # Any remaining in-band point could be a visible part of the object.
    return bool(
        counts["high"] >= 20
        and counts["support"] >= 20
        and counts["total"] == counts["support"] + counts["high"]
    )


def reconsider(before, after, source, destination, empty, full, photo):
    front = deposition_evidence(before, after, source, destination, empty, full)
    counts = coverage(before, after, source)
    record = dict(front=front, counts=counts, accepted=False)
    if not warranted(front, counts):
        return record
    wrist = photo("source_wrist")
    if wrist.step != after.frame.step or np.allclose(wrist.T, after.frame.T):
        raise ValueError("Extra view must be distinct and simultaneous")
    check = deposition_evidence(
        before, replace(after, frame=wrist), source, destination, empty, full
    )
    record.update(
        fingerprint=wrist.fingerprint,
        step=wrist.step,
        alternate=check,
        accepted=check["supported"],
    )
    return record
