"""Supplement a frozen silhouette detector with consensus across image transforms.

Channel transforms affect the proposal stage only. All measurements and quality
tests use the original RGB image. Existing labels are never renumbered.
"""

from dataclasses import dataclass
from itertools import combinations
from math import dist, pi, radians

import cv2
import numpy as np

from rua_dojo.arm import Blocked, TABLE, wrap
from rua_dojo.vision import Patch
from rua_surface import outline


@dataclass(frozen=True)
class Vote:
    source: str
    patch: Patch
    coverage: float

    @property
    def score(self):
        return 1 - self.patch.residual + self.coverage * 0.36


def transforms(smooth):
    values = smooth.astype(np.float32)
    norm = values / (values.sum(axis=2, keepdims=True) + 1.0)
    yield "chroma", np.clip((norm - 1 / 3) * 270 + 127, 0, 255).astype(np.uint8)
    yield "luma", cv2.cvtColor(smooth, cv2.COLOR_RGB2GRAY)
    yield "gamma", (np.sqrt(values / 255) * 255).astype(np.uint8)


def overlaps(a, b):
    # Reject even ambiguous proximity. Do not insert a second measurement
    # in an existing identity's neighbourhood.
    return dist(a.xy, b.xy) < (a.width + b.width) * 0.58


def agree(a, b):
    return (
        dist(a.xy, b.xy) <= 0.005
        and abs(a.width - b.width) <= 0.004
        and abs(wrap(a.yaw - b.yaw, pi / 2)) <= radians(8)
    )


def vote(rgb, field, name, image, known):
    try:
        proposed = outline.candidates(image, TABLE)
    except Blocked:
        return []
    if not proposed:
        return []
    poses = outline.initial(proposed, TABLE)
    for span in (4, 3, 2, 2, 1):
        outline.align(field, poses, TABLE, span)
    quality, coverage = outline.rate(field, poses, TABLE)
    found = []
    for j in np.argsort(-(quality + coverage * 0.36)):
        x, y, width, _ = poses[j]
        if not (quality[j] >= 0.61 and coverage[j] >= 0.79):
            continue
        if not (0.021 <= width <= 0.079 and abs(x) <= 0.45 and abs(y) <= 0.26):
            continue
        try:
            obj = outline.patch(rgb, poses[j], TABLE, quality[j])
        except Blocked:
            continue
        if any(overlaps(obj, z) for z in known):
            continue
        if not any(overlaps(obj, v.patch) for v in found):
            found.append(Vote(name, obj, float(coverage[j])))
    return found


def consensus(votes):
    pending = list(votes)
    while pending:
        group = [pending.pop(0)]
        for p in group:
            linked = [v for v in pending if overlaps(p.patch, v.patch)]
            group.extend(linked)
            pending = [v for v in pending if v not in linked]
        # Each channel can cast only one vote for an object. A chain of
        # inconsistent solutions is ambiguous even when a subset matches.
        if len(group) < 2 or len({v.source for v in group}) != len(group):
            continue
        if all(agree(u.patch, v.patch) for u, v in combinations(group, 2)):
            yield max(group, key=lambda v: v.score).patch, tuple(group)


def supplement(rgb, known):
    field, smooth = outline.image_fields(rgb)
    votes = [
        v
        for name, image in transforms(smooth)
        for v in vote(rgb, field, name, image, known.values())
    ]
    found = dict(known)
    if tuple(known) != tuple(chr(65 + i) for i in range(len(known))) or len(found) > 12:
        raise Blocked("Unexpected label set")
    sources = {}
    for obj, group in sorted(consensus(votes), key=lambda pair: pair[0].xy):
        if len(found) >= 12:
            raise Blocked("Too many competing measurements")
        label = chr(65 + len(found))
        found[label] = obj
        sources[label] = group
    return found, sources


def detect(rgb):
    return supplement(rgb, outline.detect(rgb))[0]
