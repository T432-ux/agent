"""Dual-resolution checks for tall transfers. Task and object names are not inputs."""

from dataclasses import asdict, dataclass, replace
from math import dist
import numpy as np

from catalog import observe, Feature
from controller import MEASUREMENT_FAILURES
from rua_observe.current import Exposure
from servo import Refusal

from .geometry import slopes, measure_body


@dataclass
class Options:
    regular: object
    expanded: object
    objects: dict
    flat: dict
    tilted: dict

    def dump(self):
        return dict(
            regular=self.regular.dump(),
            expanded=self.expanded.dump(),
            objects={k: asdict(x) for k, x in self.objects.items()},
            flat={a + b: v.dump() for (a, b), v in self.flat.items()},
            tilted={a + b: asdict(v) for (a, b), v in self.tilted.items()},
        )


def near(points, height, center, radius):
    delta = points[:, :2] - center
    mask = (np.linalg.norm(delta, axis=1) < radius) & (
        np.abs(points[:, 2] - height) < 0.004
    )
    p = delta[mask]
    if len(p) < 50:
        return False
    hist = np.histogram2d(*p.T, bins=10, range=((-radius, radius),) * 2)[0]
    a = np.arange(10) + 0.5 - 5
    interior = np.hypot(a[:, None], a[None, :]) <= 4.8
    return float((hist[interior] > 0).mean()) > 0.92


def platform(shaft, base, table, current, clouds):
    if base.form != "plane" or base.level - table < 0.12 or base.width < 0.135:
        raise Refusal("Not an elevated broad face")
    reserve = max(0.042, shaft.radius + 0.026)
    offset = min(0.061, base.width / 2 - reserve)
    direction = np.asarray(current[:2]) - base.xy
    length = np.linalg.norm(direction)
    if offset <= 0.015 or offset > length or length < 0.20:
        raise Refusal("No useful adjustment within the support")
    center = np.asarray(base.xy) + direction * (offset / length)
    if not all(near(p, base.level, center, reserve) for p in clouds):
        raise Refusal("No clear disk on the receiving surface")
    # Provide the supported disk to the existing local transport controller.
    return replace(
        base, xy=tuple(center.tolist()), length=2 * reserve, width=2 * reserve
    )


def same(a, b):
    return (
        dist(a.middle, b.middle) < 0.009
        and dist(a.foot, b.foot) < 0.010
        and dist(a.normal, b.normal) < 0.035
        and abs(a.depth - b.depth) < 0.015
        and abs(a.span - b.span) < 0.021
    )


def measure(fine, coarse, hand):
    if (
        fine.step != coarse.step
        or not np.array_equal(fine.T, coarse.T)
        or not np.allclose(
            fine.K[:2], coarse.K[:2] * fine.rgb.shape[0] / coarse.rgb.shape[0]
        )
    ):
        raise ValueError("Need synchronized views")
    fine, coarse = Exposure(fine), Exposure(coarse)
    scene = observe(fine, hand)
    parts = {}
    selected = {}
    tilted = {}
    empty = Options(scene, scene, parts, selected, tilted)
    narrow = [(k, x) for k, x in scene.items.items() if x.form == "stem"]
    if not narrow:
        return empty
    a, b = fine.points(), coarse.points()
    for k, item in narrow:
        try:
            primary, second = (measure_body(data, scene.table, item) for data in (a, b))
        except Refusal:
            continue
        if (
            abs(primary.radius - second.radius) < 0.003
            and abs(primary.neck - second.neck) < 0.0025
        ):
            parts[k] = primary
    if not parts:
        return empty
    clouds = [x.reshape(-1, 3) for x in (a, b)]
    for k, shaft in parts.items():
        for j, plane in scene.items.items():
            try:
                selected[k, j] = platform(shaft, plane, scene.table, hand, clouds)
            except Refusal:
                continue
    items = scene.items.copy()
    broad = slopes(b, scene.table)
    for s in slopes(a, scene.table):
        if len(items) >= 20 or sum(same(s, t) for t in broad) != 1:
            continue
        if dist(hand[:3], s.middle) < 0.15 or s.foot[2] < scene.table + 0.06:
            continue
        valid = [
            k
            for k, x in parts.items()
            if x.height <= s.depth + 0.03 and x.radius * 5 < s.span
        ]
        if not valid:
            continue
        j = chr(65 + len(items))
        items[j] = Feature(
            "incline", s.middle[:2], s.middle[2], s.foot[2], s.span, s.depth, 0.0
        )
        for k in valid:
            tilted[k, j] = s
    return Options(scene, replace(scene, items=items), parts, selected, tilted)


def inputs(photo, state):
    f = photo("initial")
    g = photo("survey")
    q = state()
    problem = None
    try:
        choices = measure(f, g, q)
    except ValueError as e:
        if not isinstance(e, Refusal) and str(e) not in MEASUREMENT_FAILURES:
            raise
        choices = None
        problem = str(e)
    return (
        dict(
            hi=f.fingerprint,
            lo=g.fingerprint,
            step=f.step,
            hand=q.tolist(),
            reason=problem,
            options=choices.dump() if choices else None,
        ),
        choices,
        f,
    )


def eligible(item):
    c = item["options"]
    return bool(c and (c["flat"] or c["tilted"]))
