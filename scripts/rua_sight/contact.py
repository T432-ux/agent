"""Test visible colour support against a moving contact, without object state."""

from math import atan2, pi

import cv2
import numpy as np

from rua_dojo.arm import TABLE, sensors, wrap
from rua_dojo.vision import project
from rua_oblique.observe import plane
from rua_glide.camera import masks
from rua_slide.geometry import rotation
from rua_steer.edges import axis, lateral

PAD = 14


def prior(state, plan, index):
    """Use the observed finger plane, so servo lag is not itself apparent slip."""
    _, p, r = sensors(state, plan["side"])
    centre = (p + r[:, 0] * 0.145)[:2]
    expected = plan["path"][index][2]
    heading = expected + wrap(atan2(-r[0, 1], r[1, 1]) - expected, pi)
    face = plan["planes"][0 if plan["forward"] or len(plan["planes"]) == 1 else 1]
    origin = centre - (face - plan["depth"]) * axis(heading)
    body = wrap(heading - plan["face"] - (0 if plan["forward"] else pi))
    return origin, body, heading


def outline(shape, xy, turn, height):
    local = shape.corners @ rotation(turn).T + xy
    points = np.vstack(
        [
            np.column_stack((local, np.full(len(local), TABLE + h)))
            for h in (0.0, height)
        ]
    )
    return project(points).reshape(2, -1, 2) - 0.5


def stamp(points, offset, dimensions):
    m = np.zeros(dimensions, np.uint8)
    a, b = np.rint(points - offset).astype(np.int32)
    cv2.fillPoly(m, [a], 1)
    cv2.fillPoly(m, [b], 1)
    for i in range(len(a)):
        cv2.fillConvexPoly(m, np.array([a[i - 1], a[i], b[i], b[i - 1]]), 1)
    return m


def compare(rgb, frame, xy, turn, heading):
    """Correlate projected prisms with the visible subset of a new colour region.

    No hidden part is invented. Masked or ambiguous measurements cannot
    authorize a new push. Displacement is expressed in the contact frame.
    """
    color, _, hsv = masks(rgb, frame.object.hue)
    # Match the projected top, bottom and visible sides, at several nearby angles.
    angles = (0.0, -0.10, 0.10, -0.22, 0.22)
    hulls = [
        outline(frame.pad.shape, xy, turn + da, frame.pose.height) for da in angles
    ]
    points = np.concatenate(hulls, axis=1).reshape(-1, 2)
    lo = np.floor(points.min(0)).astype(int) - 1
    hi = np.ceil(points.max(0)).astype(int) + 2
    if np.any(lo < PAD) or np.any(hi + PAD > [640, 480]) or np.max(hi - lo) > 175:
        return dict(status="edge")
    target = tuple((hi - lo)[::-1])
    x, y = lo - PAD
    w, h = hi + PAD
    roi = color[y:h, x:w].astype(np.uint8)
    total = cv2.countNonZero(roi)
    stamps = [stamp(g, lo, target) for g in hulls]
    expected = cv2.countNonZero(stamps[0])
    base = dict(colour=total, area=expected)
    if total < max(38, 0.14 * expected) or total > 1.48 * expected:
        return dict(status="unknown", **base)
    # Penalize covering clearly visible table colour. Neutral robot and
    # pad pixels cannot count as evidence against a candidate.
    _, sat, value = cv2.split(hsv[y:h, x:w])
    background = (sat > 69) & (value > 50) & (roi == 0)
    weights = roi.astype(np.float32) - 0.35 * background.astype(np.float32)
    scores = np.stack(
        [cv2.matchTemplate(weights, t.astype(np.float32), cv2.TM_CCORR) for t in stamps]
    )
    scores = np.rint(scores * 20.0) / 20.0
    grid = np.arange(-PAD, PAD + 1)
    reg = np.hypot(grid[:, None], grid[None, :]) * 0.002
    rank = scores / expected - reg[None, :, :] - np.abs(angles)[:, None, None] * 0.13
    j, b, a = np.unravel_index(np.argmax(rank), scores.shape)
    dx, dy = int(a - PAD), int(b - PAD)
    covered = cv2.countNonZero(roi[b : b + target[0], a : a + target[1]] & stamps[j])
    gain = (scores[j, b, a] - scores[0, PAD, PAD]) / expected
    centre = project([[*xy, TABLE]])[0]
    delta = plane(np.array([centre + [dx, dy], centre]))
    shift = delta[0] - delta[1]
    return dict(
        status="seen" if covered >= 0.70 * total else "lost",
        **base,
        pixels=[dx, dy],
        turn=angles[j],
        covered=int(covered),
        gain=round(float(gain), 5),
        along_mm=round(1000 * float(shift @ axis(heading)), 3),
        cross_mm=round(1000 * float(shift @ lateral(heading)), 3),
    )
