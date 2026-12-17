"""Assess a reported placement from the latest camera stream only."""

from dataclasses import dataclass
from math import dist, isfinite

from rua_relative.form import compact
from rua_relative.plan import parse

WINDOW = 10


@dataclass(frozen=True)
class View:
    tick: int
    rgbd: str
    pieces: dict

    @classmethod
    def from_shot(cls, shot):
        return cls(
            shot.tick,
            shot.fingerprint,
            {
                k: dict(
                    xy=list(r.xy),
                    top=r.z,
                    width=r.width,
                    length=r.length,
                    hue=r.hue,
                )
                for k, r in shot.regions.items()
                if r.kind == "piece"
            },
        )


def match(before, now):
    """A letter identifies a region within one exposure, never across frames."""
    if not before or len(before) != len(now):
        raise ValueError("Different number of visible surfaces")
    used = set()
    positions = {}
    for key, reference in before.items():
        options = []
        for label, surface in now.items():
            value = abs(surface["hue"] - reference["hue"])
            if min(value, 180 - value) < 6:
                options.append(label)
        if len(options) != 1 or options[0] in used:
            raise ValueError("Ambiguous visual identity")
        used.add(options[0])
        r = now[options[0]]
        for v in (r, reference):
            if (
                len(v["xy"]) != 2
                or not 0 <= v["hue"] <= 180
                or not all(map(isfinite, (*v["xy"], v["top"], v["width"], v["length"])))
            ):
                raise ValueError("Invalid measurement")
        if max(abs(reference[k] - r[k]) for k in ("top", "width", "length")) > 0.007:
            raise ValueError("Changed height or contour")
        positions[key] = r["xy"]
    return positions


def confirm(start, first_tick, frames, program, *, history):
    """Compare the same final exposure with or without the preceding exposures."""
    limit = WINDOW if history else 1
    if len(frames) != limit or [v.tick for v in frames] != list(
        range(first_tick + WINDOW - limit, first_tick + WINDOW)
    ):
        raise ValueError("Missing, repeated or stale samples")
    if not start.tick == 0 or first_tick <= 0:
        raise ValueError("Wrong exposure clock")
    try:
        code = compact(program, "form", start.pieces)
        moves = parse(code, start.pieces)
        if (
            len(moves) != 2
            or moves[0].piece != moves[1].origin
            or moves[1].piece == moves[1].origin
        ):
            raise ValueError("No supported final relationship")
        last = moves[-1]
        targets = (last.origin, last.piece)
        anchors = []
        for view in frames:
            points = match(start.pieces, view.pieces)
            for k, p in points.items():
                if k not in targets and dist(p, start.pieces[k]["xy"]) > 0.015:
                    raise ValueError("Other object moved")
            anchor = points[last.origin]
            anchors.append(anchor)
            if dist(last.target(anchor), points[last.piece]) > 0.010:
                raise ValueError("Unsupported final placement")
            if dist(anchor, anchors[0]) > 0.002:
                raise ValueError("Reference still moving")
        return None
    except ValueError as exc:
        return str(exc)
