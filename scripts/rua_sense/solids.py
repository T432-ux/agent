"""Test the context outside a candidate before treating it as a separate solid."""

from itertools import combinations
from math import dist

import cv2
import numpy as np

from rua_dojo.arm import TABLE, Blocked
from rua_peers.proposals import refine
from rua_survey.selection import support
from rua_surface import outline


def exterior(rgb, response, item):
    pose = np.array([[*item.xy, item.width, item.yaw]])
    pixels = outline.transform(pose, TABLE)[0][0]
    hull = cv2.convexHull(np.rint(pixels).astype(np.int32))
    canvas = np.zeros(response.shape, np.uint8)
    cv2.fillConvexPoly(canvas, hull, 1)
    outer = cv2.dilate(canvas, np.ones((13, 13), np.uint8))
    inner = cv2.dilate(canvas, np.ones((5, 5), np.uint8))
    ring = outer > inner
    if int(ring.sum()) < 90:
        raise Blocked("Not enough context around contour")
    exposed = float((response[ring] < 1).mean())
    deviation = float(rgb[ring].std(axis=0).max())
    return dict(
        table=round(exposed, 5),
        deviation=round(deviation, 4),
        clear=bool(exposed >= 0.58 and deviation <= 36),
    )


def references(items):
    """Infer a scale only if two independent high-quality fits agree."""
    pairs = []
    for a, b in combinations(items, 2):
        width = (a.width + b.width) / 2
        if abs(a.width - b.width) > 0.055 * width or max(a.residual, b.residual) > 0.20:
            continue
        pairs.append((a.residual + b.residual, width))
    if not pairs:
        return None
    loss, scale = min(pairs)
    if any(
        abs(w - scale) > 0.10 * scale and score - loss <= 0.10 for score, w in pairs
    ):
        return None
    return scale


def augment(rgb, remaining, scale):
    weak = [
        (p, q, c)
        for p, q, c in outline.fitting(rgb)
        if q >= 0.43
        and c >= 0.50
        and (q < 0.61 or c < 0.79)
        and 0.70 * scale <= p[2] <= 1.65 * scale
        and all(dist(p[:2], old.xy) > 1.5 * scale for old in remaining)
    ]
    if len(weak) > 6 or not weak:
        return
    field, _ = outline.image_fields(rgb)
    adapted = None
    for seed, confidence, coverage in weak:
        method = "raw"
        match = refine(field, seed, scale)
        if match is None:
            # Weak contrast alone is never a proposal. Require a coherent
            # original estimate at the same size and position before checking
            # a local contrast transform, then compare the two once more.
            if (
                confidence < 0.53
                or coverage < 0.60
                or abs(seed[2] - scale) > 0.08 * scale
            ):
                continue
            if adapted is None:
                adapted, _ = outline.image_fields(
                    cv2.detailEnhance(rgb, sigma_s=12, sigma_r=0.24)
                )
            method = "contrast"
            match = refine(adapted, seed, scale)
            if match is None or dist(match[0][:2], seed[:2]) > 0.004:
                continue
        pose, strength, share, count = match
        if any(dist(pose[:2], other.xy) < 1.5 * scale for other in remaining):
            continue
        original, support = outline.rate(field, pose[None], TABLE)
        # Do not pass normalized contrast as the raw appearance fingerprint.
        item = outline.patch(rgb, pose, TABLE, original[0])
        yield (
            item,
            dict(
                method=method,
                width=scale,
                seed=list(seed),
                strength=strength,
                share=share,
                converged=count,
                raw=float(original[0]),
                coverage=float(support[0]),
            ),
        )


def screen(rgb, items):
    _, response = support(rgb)
    context = {k: exterior(rgb, response, v) for k, v in items.items()}
    visible = [v for k, v in items.items() if context[k]["clear"]]
    scale = references(visible)
    recovered = []
    if scale is not None:
        for item, proof in augment(rgb, visible, scale):
            evidence = exterior(rgb, response, item)
            if evidence["clear"]:
                visible.append(item)
                recovered.append(dict(observed=item.dump(), context=evidence, **proof))
    if len(visible) > 12:
        raise Blocked("Too many separate candidates")
    return (
        {chr(65 + j): p for j, p in enumerate(sorted(visible, key=lambda p: p.xy))},
        context,
        recovered,
    )
