"""Re-acquire one partly occluded support from visible arcs, never from its old pose alone."""

from math import dist

import cv2
import numpy as np

from rua_dojo.arm import Blocked
from rua_layout import board
from rua_surface.tracking import agrees


def arc(rgb, prior):
    mask = np.uint8(
        np.linalg.norm(rgb - np.asarray(prior.rim, dtype=float), axis=2) < 52
    )
    fits = []
    # A contour can have a bite where the cube hides the far part of the
    # rim. Reconstruct the convex hull of this exposure only and measure the
    # original pixels supporting its perimeter in all four quadrants.
    for c in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0]:
        x, y, w, h = cv2.boundingRect(c)
        if not (15 <= min(w, h) and max(w, h) <= 92):
            continue
        if dist((x + w / 2, y + h / 2), prior.centre) > 4:
            continue
        canvas = np.zeros_like(mask)
        cv2.fillConvexPoly(canvas, cv2.convexHull(c), 1)
        boundary = cv2.findContours(canvas, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[
            0
        ][0]
        proposal = board.disk(rgb, boundary)
        if (
            not proposal
            or proposal.error > 0.035
            or dist(proposal.xy, prior.xy) > 0.004
            or abs(proposal.diameter - prior.diameter) > 0.006
            or board.difference(proposal.rim, prior.rim) > 52
        ):
            continue
        u, v = boundary[:, 0, :].T
        measured = mask[v, u] > 0
        sector = (u > proposal.centre[0]).astype(int) * 2 + (v > proposal.centre[1])
        fractions = [
            float(measured[sector == j].mean()) for j in range(4) if np.any(sector == j)
        ]
        if len(fractions) == 4 and min(fractions) >= 0.36 and measured.mean() >= 0.72:
            fits.append(
                (proposal, dict(fraction=float(measured.mean()), quadrants=fractions))
            )
    if len(fits) != 1:
        raise Blocked("Incomplete evidence for the obscured support")
    return fits[0]


def restore(rgb, reference, state):
    disks = board.circles(rgb)
    pads = []
    result = None
    for i, p in enumerate(reference.pads):
        near = [
            v
            for v in disks
            if dist(v.xy, p.xy) < 0.008
            and abs(p.diameter - v.diameter) < 0.012
            and board.difference(v.rim, p.rim) < 72
        ]
        if len(near) == 1:
            pads.append(near[0])
            continue
        if near or result is not None or i not in state:
            raise Blocked("Cannot restore multiple, ambiguous or vacant supports")
        current, measure = arc(rgb, p)
        result = dict(index=i, observed=current.dump(), **measure)
        pads.append(current)
    if result is None:
        raise Blocked("No missing support for a second measurement")
    placed = board.measurement(rgb, pads)
    if set(placed) != set(state):
        raise Blocked("Measured occupancy disagrees with transfer")
    found = []
    for before, idx in zip(reference.pieces, state, strict=True):
        item = placed[idx]
        if (
            abs(item.width - before.width) > 0.007
            or not agrees(item, before)
            or dist(item.xy, reference.pads[idx].xy)
            > 0.17 * reference.pads[idx].diameter
        ):
            raise Blocked("Piece pose or appearance disagrees with assignment")
        found.append(item)
    return tuple(found), result
