"""Search uncertain gradient components using the scale of high-confidence neighbours."""

from math import dist
import numpy as np

from rua_dojo.arm import Blocked, TABLE, wrap
from rua_surface import outline


def refine(field, seed, width):
    # Explore multiple centres and orientations around a weak local fit.
    # A shadow can enlarge a contour by a substantial fraction of the body.
    shifts = np.linspace(-0.5, 0.5, 5)
    poses = np.array(
        [
            [seed[0] + dx * width, seed[1] + dy * width, width, angle]
            for dx in shifts
            for dy in shifts
            for angle in np.arange(-3, 4) * np.pi / 14
        ]
    )
    for span in (4, 3, 2, 2, 1):
        outline.align(field, poses, TABLE, span)
        poses[:, 2] = width
    # Let the measurement vary freely before scoring the original pixels.
    for span in (2, 1):
        outline.align(field, poses, TABLE, span)
    strength, coverage = outline.rate(field, poses, TABLE)
    rank = np.argsort(-(strength + 0.36 * coverage))
    valid = [
        i
        for i in rank
        if strength[i] >= 0.68
        and coverage[i] >= 0.86
        and abs(poses[i, 2] - width) <= 0.08 * width
        and 0.021 <= poses[i, 2] <= 0.079
        and abs(poses[i, 0]) <= 0.45
        and abs(poses[i, 1]) <= 0.26
        and dist(seed[:2], poses[i, :2]) <= 1.35 * width
    ]
    # Only near-ties support the orientation. A much weaker fit rotated
    # against one shaded face is not independent evidence of ambiguity.
    quality = strength + 0.36 * coverage
    if valid:
        valid = [i for i in valid if quality[valid[0]] - quality[i] <= 0.04]
    if len(valid) < 3:
        return None
    j = valid[0]
    if any(
        dist(poses[i, :2], poses[j, :2]) > 0.12 * width
        or abs(wrap(poses[i, 3] - poses[j, 3], np.pi / 2)) > 0.18
        for i in valid
    ):
        return None
    return poses[j], float(strength[j]), float(coverage[j]), len(valid)


def recover(rgb, items):
    """Do not consult the task instruction or expected count to produce a box."""
    if not 2 <= len(items) <= 4:
        return []
    widths = np.array([p.width for p in items.values()])
    width = float(np.median(widths))
    if not 0.021 <= width <= 0.079 or np.ptp(widths) > 0.055 * width:
        return []
    field, _ = outline.image_fields(rgb)
    weak = [
        (p, q, c)
        for p, q, c in outline.fitting(rgb)
        if 0.43 <= q
        and c >= 0.5
        and (q < 0.61 or c < 0.79)
        and 0.70 * width <= p[2] <= 1.65 * width
        and all(dist(p[:2], old.xy) > 1.5 * width for old in items.values())
    ]
    if len(weak) > 3:
        return []
    found = []
    for p, q, c in weak:
        result = refine(field, p, width)
        if result is None:
            continue
        pose, strength, share, count = result
        if any(dist(pose[:2], old.xy) < 1.50 * width for old in items.values()):
            continue
        if any(dist(pose[:2], other.xy) < 1.50 * width for other, _ in found):
            raise Blocked("Ambiguous neighbouring outlines")
        item = outline.patch(rgb, pose, TABLE, strength)
        found.append(
            (
                item,
                dict(
                    reference=width,
                    initial=list(p),
                    original_strength=float(q),
                    original_share=float(c),
                    strength=strength,
                    share=share,
                    converged=count,
                ),
            )
        )
    return found
