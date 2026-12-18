"""Bind a semantic proposal to a measured silhouette, never directly to a reach."""

from math import dist
import cv2
import numpy as np

from rua_dojo.arm import Blocked, TABLE
from rua_grounding.boxes import read
from rua_surface import outline
from . import solids


def coherent(items):
    """Drop outliers only when a unique, tight physical scale is evident."""
    groups = set()
    for ref in items:
        group = tuple(
            i
            for i, other in enumerate(items)
            if abs(ref.width - other.width) < 0.075 * ref.width
        )
        if len(group) >= 3:
            groups.add(group)
    maximal = [a for a in groups if not any(set(a) < set(b) for b in groups)]
    if len(maximal) == 1:
        keep = maximal[0]
        centre = np.median([items[i].width for i in keep])
        if all(
            i in keep or abs(x.width - centre) > 0.19 * centre
            for i, x in enumerate(items)
        ):
            return [items[i] for i in keep]
    return list(items)


def bind(rgb, field, region):
    poses = outline.initial([region], TABLE)
    for span in (4, 3, 2, 2, 1):
        outline.align(field, poses, TABLE, span)
    quality, coverage = outline.rate(field, poses, TABLE)
    j = int((quality + 0.36 * coverage).argmax())
    x, y, w, _ = poses[j]
    if not (
        0.022 <= w <= 0.077
        and abs(x) <= 0.45
        and abs(y) <= 0.26
        and quality[j] >= 0.61
        and coverage[j] >= 0.79
    ):
        raise Blocked("Proposal lacks a consistent physical cube outline")
    part = outline.patch(rgb, poses[j], TABLE, quality[j])
    a, b, c, d = part.box
    if (
        dist((a + c / 2, b + d / 2), region[:2]) > max(3, 0.22 * min(c, d))
        or abs(c - region[2]) > max(4, 0.32 * c)
        or abs(d - region[3]) > max(4, 0.32 * d)
    ):
        raise Blocked("Contour far from initial proposal")
    return part


def channels(rgb, field, scale, old):
    """For connected background patterns test independent colour-plane edges."""
    smooth = cv2.GaussianBlur(rgb, (3, 3), 0.6)
    seeds = []
    for band in cv2.split(smooth):
        edges = cv2.Canny(band, 50, 110, L2gradient=True)
        for c in cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)[0]:
            x, y, w, h = cv2.boundingRect(c)
            if not (
                10 <= min(w, h)
                and max(w, h) <= 60
                and 100 < y + h / 2 < 335
                and cv2.contourArea(cv2.convexHull(c)) > 0.50 * w * h
            ):
                continue
            seeds.append([x + w / 2, y + h / 2, w, h])
    if not seeds or len(seeds) > 240:
        return []
    poses = outline.initial(seeds, TABLE)
    poses[:, 2] = scale
    for span in (4, 3, 2, 2, 1):
        outline.align(field, poses, TABLE, span)
        if span > 2:
            poses[:, 2] = scale
    q, c = outline.rate(field, poses, TABLE)
    found = []
    for j in np.argsort(-(q + 0.36 * c)):
        x, y, w, _ = poses[j]
        if not (
            abs(x) <= 0.45
            and abs(y) <= 0.26
            and 0.022 <= w <= 0.077
            and abs(w - scale) < 0.05 * scale
            and q[j] >= 0.84
            and c[j] >= 0.94
        ):
            continue
        if any(dist((x, y), part.xy) < 1.2 * scale for part in old + found):
            continue
        agree = (
            (np.linalg.norm(poses[:, :2] - [x, y], axis=1) < 0.003)
            & (abs(poses[:, 2] - w) < 0.003)
            & (q > 0.78)
            & (c > 0.90)
        )
        if agree.sum() < 3:
            continue
        try:
            found.append(outline.patch(rgb, poses[j], TABLE, q[j]))
        except Blocked:
            continue
    return found


def inspect(rgb, locate, mark):
    """Use sparse physical contours first. Recheck unsegmented scenes locally."""
    try:
        raw = outline.detect(rgb)
        selected, context, extra = solids.screen(rgb, raw)
        mark(
            "isolation",
            raw={k: v.dump() for k, v in raw.items()},
            context=context,
            recovered=extra,
        )
        parts = coherent(list(selected.values()))
        if len(parts) >= 3:
            return {chr(i + 65): p for i, p in enumerate(parts)}
    except Blocked as exc:
        mark("dense", detail=str(exc))
    answer = locate()
    mark("ground", response=answer)
    regions = read(answer["text"], "S")
    field, _ = outline.image_fields(rgb)
    valid = []
    for box in regions:
        try:
            part = bind(rgb, field, box)
        except Blocked as exc:
            mark("discard", box=box, detail=str(exc))
            continue
        if any(dist(x.xy, part.xy) < 0.6 * (x.width + part.width) for x in valid):
            raise Blocked("Overlapping measured proposals")
        valid.append(part)
    scale = solids.references(valid)
    if len(valid) < len(regions) and scale is not None:
        extra = channels(rgb, field, scale, valid)
        mark("planes", scale=float(scale), recovered=[x.dump() for x in extra])
        if len(extra) + len(valid) <= 4:
            valid.extend(extra)
    if not 2 <= len(valid) <= 4:
        raise Blocked("Insufficient corroborated geometry")
    return {chr(65 + i): p for i, p in enumerate(sorted(valid, key=lambda p: p.xy))}
