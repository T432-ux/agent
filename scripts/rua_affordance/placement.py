"""Convert two measured references into a single physical transfer."""

from dataclasses import replace
import math
import numpy as np

from articulation import span
from catalog import Feature
from contact import Pinch, choose
from rings import Rim, ridges
from servo import MotionStop, Refusal, Servo


def pocket(scene, pull):
    """Measure the exposed floor behind a displaced pull, staying inside both lips."""
    n = np.asarray(pull.normal)
    options = []
    for q in scene.items.values():
        if q.form != "plane" or not 0.005 < pull.top - q.top < 0.090:
            continue
        rel = np.asarray(pull.xy) - q.xy
        depth = float(rel @ n)
        if 0.048 < depth < 0.205 and np.linalg.norm(rel - depth * n) < 0.055:
            options.append(q)
    if len(options) != 1:
        raise Refusal("Need a unique visible floor behind the pull")
    surface = options[0]
    # The optical axis foreshortens the back of an open box. Use the
    # observed gap to the front of the top deck to estimate free depth.
    depths = []
    for q in scene.items.values():
        if q.form == "plane" and q.top > pull.top:
            delta = np.asarray(pull.xy) - q.xy
            size = delta @ n - span(q, n)
            if 0.12 < size < 0.25 and np.linalg.norm(delta - size * n) < 0.15:
                depths.append(size)
    offset = (
        min(depths) * 0.5 + 0.015
        if depths
        else float((np.asarray(pull.xy) - surface.xy) @ n)
    )
    xy = tuple(map(float, np.asarray(pull.xy) - n * offset))
    return replace(surface, xy=xy, top=pull.top + 0.035, level=surface.top)


def landing(scene, op, source, target):
    if op in ("L", "R"):
        u = np.array([0.0, -1.0 if op == "L" else 1.0])
        shift = span(source, u) + span(target, u) + 0.030
        xy = tuple(map(float, np.asarray(target.xy) + shift * u))
        radius = max(0.06, source.width * 0.60)
        if np.max(np.abs(xy)) + radius > 0.41:
            raise Refusal("Relative placement exceeds measured table")
        if any(
            p is not source
            and p is not target
            and math.dist(p.xy, xy) < radius + min(p.width, p.length) * 0.48
            for p in scene.items.values()
        ):
            raise Refusal("Occupied relative destination")
        return Feature(
            "plane", xy, scene.table, scene.table, 2 * radius, 2 * radius, 0.0
        )
    if target.form == "pull" and op == "I":
        return pocket(scene, target)
    if target.form not in ("rim", "plane"):
        raise Refusal("Target lacks a measured support")
    return target


def as_rim(f):
    if f.ring:
        return f.ring
    if f.form != "plane":
        raise Refusal("Missing landing geometry")
    # contact.choose uses only centre, height, landing level and radius
    # for a destination. A plane's inscribed disk is a conservative bound.
    return Rim(f.xy, f.width / 2, f.top, f.level, 0, 0.0, (0, 0))


def escape(scene, source):
    """Clear raised projections with the held edge before a full lift."""
    offsets = []
    for q in scene.items.values():
        if q.form != "pull" or q.top < source.top + 0.045:
            continue
        normal = np.asarray(q.normal)
        v = np.asarray(source.xy) - q.xy
        gap = float(v @ normal)
        if (
            0 < gap < source.width * 0.5 + q.width
            and np.linalg.norm(v - normal * gap) < (source.width + q.length) * 0.5
        ):
            offsets.append(normal * min(0.088, source.width * 0.5 + q.width * 2 - gap))
    if not offsets:
        return None
    offset = max(offsets, key=np.linalg.norm)
    if any(a @ offset < 0 for a in offsets):
        raise Refusal("Conflicting directions to leave the overhang")
    end = np.asarray(source.xy) + offset
    if np.max(abs(end)) > 0.385 or any(
        q is not source
        and q.form != "pull"
        and math.dist(end, q.xy) < (q.width + source.width) * 0.5 + 0.009
        for q in scene.items.values()
    ):
        raise Refusal("No space to withdraw a held vessel")
    return offset


class Uncover(Pinch):
    def __init__(self, *args, grip, offset, **kwargs):
        super().__init__(*args, **kwargs)
        self.offset = np.r_[offset, 0.0]
        self.point = np.asarray(grip)

    def drive(self, target, yaw, close, phase, **kw):
        if phase == "lift":
            low = self.point + [0.0, 0.0, 0.022]
            super().drive(low, yaw, True, "raise", tolerance=0.008)
            super().drive(low + self.offset, yaw, True, "leave", tolerance=0.008)
            if self.feedback[7] < 0.0015:
                raise MotionStop("No held material at withdrawal")
            target = target + self.offset
        super().drive(target, yaw, close, phase, **kw)


def carry_rim(scene, f, state, advance, photo, source, dest, info):
    ref = dict(S=source.ring, D=as_rim(dest))
    route = choose(f, scene.table, ref, "S", "D", state())
    if dest.top - dest.level > 0.025:
        route = replace(
            route, release=(*route.release[:2], max(dest.top + 0.015, route.release[2]))
        )
    shift = escape(scene, source)
    if shift is None:
        jaw = Pinch(state, advance, photo, witness=info["feedback"])
    else:
        decrease = min(0.006, route.rim_depth * 0.40)
        route = replace(
            route,
            grip=(*route.grip[:2], route.grip[2] + decrease),
            rim_depth=route.rim_depth - decrease,
        )
        info["withdrawal"] = shift.tolist()
        jaw = Uncover(
            state,
            advance,
            photo,
            grip=route.grip,
            offset=shift,
            witness=info["feedback"],
        )
    info["grasp"] = route.dump()
    info["marks"] = jaw.marks
    jaw.run(route)


def body(scene, state, advance, photo, s, d, info):
    if s.form not in ("pinch", "stem", "tab", "cap") or s.width > 0.073:
        raise Refusal("Unmeasured or excessive closing span")
    if (
        s.top - scene.table < 0.018
        or d.width < s.width + 0.005
        or math.dist(s.xy, d.xy) < 0.06
    ):
        raise Refusal("Insufficient space for the body")
    yaw = s.yaw
    z = max(scene.table + 0.015, min(scene.table + 0.022, s.top - 0.006), s.top - 0.025)
    if s.form == "cap":
        z = s.top - 0.005
    elif s.form == "stem":
        z = s.top - 0.031
    grab = np.r_[s.xy, z]
    delta = z - scene.table
    end = np.asarray(d.xy)
    if d.top - scene.table > 0.145 and d.width > 0.135:
        end = (
            end - end / np.linalg.norm(end) * min(d.width * 0.18, 0.027)
            if np.linalg.norm(end) > 0.235
            else end
        )
    release = np.r_[end, d.level + delta + 0.017]
    # A tall side wall can block an opening even when the base would fit.
    if d.top > release[2] + 0.018:
        release[2] = d.top + 0.012
    a = np.asarray(s.xy)
    u = end - a
    over = max(s.top + 0.06, release[2] + 0.030)
    for p in scene.items.values():
        dist = np.linalg.norm(
            (np.asarray(p.xy) - a)
            - np.clip((np.asarray(p.xy) - a) @ u / (u @ u), 0.0, 1.0) * u
        )
        if p is not s and dist < 0.035 + 0.5 * min(0.16, p.width):
            over = max(over, p.top + delta + 0.035)
    if over > scene.table + 0.429 or np.max(abs(np.r_[s.xy, d.xy])) > 0.405:
        raise Refusal("Transfer exceeds the table workspace")
    order = [np.r_[s.xy, over], np.r_[end, over]]
    info["grasp"] = dict(
        grip=grab.tolist(), release=release.tolist(), transit=float(over), yaw=yaw
    )
    arm = Servo(state, advance, photo)
    info["marks"] = arm.marks
    home = arm.feedback[:3].copy()
    arm.drive(order[0], yaw, False, "approach", tolerance=0.008)
    arm.drive(grab, yaw, False, "descend", sustain=1, tolerance=0.005)
    arm.drive(grab, yaw, True, "close", sustain=11, tolerance=0.007, limit=19)
    info["feedback"]["closed_m"] = float(arm.feedback[7])
    if not 0.006 < arm.feedback[7] < 0.076:
        raise MotionStop("Uncertain grasp span")
    arm.drive(order[0], yaw, True, "lift", tolerance=0.008, sustain=2)
    info["feedback"]["lifted_m"] = float(arm.feedback[7])
    if arm.feedback[7] < 0.006 or arm.feedback[2] - grab[2] < 0.043:
        raise MotionStop("Failed to retain the body")
    arm.drive(order[1], yaw, True, "carry", tolerance=0.009, sustain=2)
    if arm.feedback[7] < 0.006:
        raise MotionStop("Empty after transport")
    arm.drive(release, yaw, True, "lower", tolerance=0.009, sustain=1)
    arm.drive(release, yaw, False, "open", tolerance=0.010, sustain=10)
    if arm.feedback[7] < 0.063:
        raise MotionStop("No release evidence")
    arm.drive(order[1], yaw, False, "withdraw", tolerance=0.009, sustain=3)
    arm.drive(home, 0.0, False, "clear", tolerance=0.010, sustain=10)


def landed(frame, before, s, dest):
    """Require loss of the original elevated surface and material over the support."""
    xyz = frame.points()[::2, ::2].reshape(-1, 3)
    appear = np.linalg.norm(xyz[:, :2] - dest.xy, axis=1)
    origin = np.linalg.norm(xyz[:, :2] - s.xy, axis=1)
    radius = float(np.clip(0.55 * s.width, 0.018, 0.075))
    rise = s.top - (s.level if s.ring else before.table)
    empty = (origin < radius) & (abs(xyz[:, 2] - s.top) < 0.009)
    arrived = (
        (appear < radius)
        & (xyz[:, 2] > dest.level + 0.48 * rise)
        & (xyz[:, 2] < dest.level + rise + 0.035)
    )
    new_count, old_count = int(arrived.sum()), int(empty.sum())
    ok = old_count < 25 and new_count >= 24
    level = None
    if s.ring:
        # A rim can rest on the lip of a second container. Measure the
        # material above the receiving floor and exclude the lip itself.
        x = ridges(frame.points(), before.table) - np.r_[dest.xy, dest.level]
        radial = np.linalg.norm(x[:, :2], axis=1)
        x = x[
            (abs(radial - s.width * 0.5) < 0.022)
            & (x[:, 2] > rise - 0.020)
            & (x[:, 2] < rise + 0.025)
            & (abs(x[:, 2] - (dest.top - dest.level)) > 0.004)
        ]
        if len(x) < 45:
            ok = False
        else:
            plane = np.linalg.lstsq(
                np.c_[x[:, :2], np.ones(len(x))], x[:, 2], rcond=None
            )[0]
            spread = float(np.ptp(np.percentile(x[:, 2], [5, 95])))
            tilt = float(np.linalg.norm(plane[:2]))
            level = dict(
                height=float(plane[2]), tilt=tilt, spread=spread, points=len(x)
            )
            ok = (
                ok
                and tilt < 0.12
                and spread <= max(0.006, s.width * 0.075)
                and abs(float(plane[2]) - rise) < 0.019
            )
    return dict(
        step=frame.step,
        old_count=old_count,
        new_count=new_count,
        level=level,
        confirmed=bool(ok),
    )
