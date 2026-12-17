"""Find opposing directions with two separated supports on a measured outline."""

from dataclasses import dataclass
from math import atan2, cos, pi, sin

import numpy as np

from rua_slide.geometry import Uncertain, rectangles, rotation


@dataclass(frozen=True)
class Guide:
    # In mark coordinates, travel parallel to heading or in the opposite direction.
    heading: float
    normal: tuple  # first surface along either direction, expressed in that direction
    half_span: float  # finger centre from the midway line
    radius: float  # lower bound for turn radius

    def plane(self, forward):
        return self.normal[0 if forward else 1]


def support(part):
    """Require a clear approach for two contacts on either side of the centroid.

    The two contacts push in the same direction. They need not be on the
    same edge, but must be coplanar to within the image fit uncertainty.
    """
    axis, boxes = rectangles(part)
    answer = []
    for a in [axis, axis + pi / 2]:
        r = rotation(a)
        pos = np.array([pt @ r for pt, w, h in boxes])
        sizes = np.array([[w, h] for pt, w, h in boxes])
        if a != axis:
            sizes = sizes[:, ::-1]
        mass = np.prod(sizes, axis=1)
        moment = float(np.average((pos**2 + sizes**2 / 3).sum(axis=1), weights=mass))
        if not 0.00008 < moment < 0.01:
            continue
        # Intersect an entire narrow band around each pad. A small indentation
        # under either tip is enough to make a one-sided impact likely.
        coords = np.arange(-45, 46) * 0.001
        inside = np.abs(pos[:, 1, None] - coords) <= sizes[:, 1, None]
        low = np.min(
            np.where(inside, (pos[:, 0] - sizes[:, 0])[:, None], np.inf), axis=0
        )
        high = np.min(
            np.where(inside, (-pos[:, 0] - sizes[:, 0])[:, None], np.inf), axis=0
        )
        for d in range(17, 38):
            band = np.abs(np.abs(coords) - d * 0.001) <= 0.0061
            if not (np.isfinite(low[band]).all() and np.isfinite(high[band]).all()):
                continue
            if max(np.ptp(low[band]), np.ptp(high[band])) > 0.0028:
                continue
            planes = tuple(float(np.median(h[band])) for h in [low, high])
            if -sum(planes) < 0.011:
                continue
            # Use a wide baseline, with extra allowance on both flanks.
            margin = 0
            for k in range(7, 13):
                wider = np.abs(np.abs(coords) - d * 0.001) <= k * 0.001 + 0.0001
                if any(
                    np.max(np.abs(h[wider] - t)) > 0.003
                    for h, t in zip((low, high), planes, strict=True)
                ):
                    break
                margin += 1
            spacing = d * 0.001
            radius = 1.18 * max(0.056, 1.65 * moment / (spacing - 0.002))
            if radius <= 0.165:
                answer.append(
                    (margin + d * 0.08 - radius, Guide(a, planes, spacing, radius))
                )
    if not answer:
        raise Uncertain("No separated pairs of accessible faces")
    return max(answer, key=lambda x: x[0])[1]


def axis(a):
    return np.array([cos(a), sin(a)])


def lateral(a):
    return np.array([-sin(a), cos(a)])


def bearing(v):
    return atan2(v[1], v[0])
