"""Point to the subject independently of its mechanical eligibility.

Objects that have no suitable controller may still need to be identified.
A displayed observation can veto a proposed grasp but never create a new one.
"""

from base64 import b64encode
from dataclasses import dataclass, asdict
from hashlib import sha256
from io import BytesIO
from math import dist
import json
import re

from PIL import Image, ImageDraw, ImageFont

from catalog import clear_arm, Feature, pixel
from sensing import measure
from rua_palette.controls import candidates, OPS

GUIDE = (
    "Point to the item the user wants physically picked up or pushed. "
    "Do not choose the support, destination, drawer handle or nearby substitute. "
    "The front of the table is at the bottom. A tag follows a thin line back to its point. "
    "Tags mark observations, not promises the hand can move them. "
    "Choose exactly one offered letter if it clearly identifies that item. "
    "Choose X if the requested item has no offered letter, there is no unique moving item, "
    "the request was canceled, or the evidence is insufficient."
)
REVOKED = " Cancel that placement. Keep still and do not move any object."
OPS_BY_CODE = {v: k for k, v in OPS.items()}


@dataclass(frozen=True)
class Dot:
    xyz: tuple
    uv: tuple
    length: float
    width: float

    def dump(self):
        return asdict(self)


def point(frame, feature):
    return Dot(
        tuple(map(float, (*feature.xy, feature.top))),
        pixel(frame, feature),
        float(feature.length),
        float(feature.width),
    )


def survey(frame, hand, scene):
    """Add detached visible regions without changing the contact planner."""
    if frame.step != scene.step or not scene.items:
        raise ValueError("Missing matching measurements")
    observed = {k: point(frame, v) for k, v in scene.items.items()}
    if list(observed) != list("ABCDEFGHIJKLMNOPQRST"[: len(observed)]):
        raise ValueError("Unexpected contact tags")
    if len(observed) >= 20:
        return observed
    import numpy as np

    for p in measure(frame, 1).patches.values():
        if (
            p.clipped
            or p.length > 0.205
            or p.width < 0.011
            or p.top - scene.table < 0.009
        ):
            continue
        if not clear_arm(np.r_[p.xy, p.top], hand):
            continue
        if any(
            dist(p.xy, x.xyz[:2]) < max(0.022, min(0.065, x.width * 0.45))
            for x in observed.values()
        ):
            continue
        item = Feature(
            "passive", tuple(p.xy), p.top, scene.table, p.length, p.width, p.yaw
        )
        extra = point(frame, item)
        if any(dist(extra.uv, x.uv) < 32 for x in observed.values()):
            continue
        observed[chr(65 + len(observed))] = extra
        if len(observed) == 20:
            break
    return observed


def subject(code):
    """Use the intended mover only to define a comparison, never as a hint."""
    if not code:
        return None
    items = [s for s in code.split(".") if re.fullmatch(r"[GILRP][A-T]{2}", s)]
    return items[0] if len(items) == 1 else None


def available(scene, command):
    if not subject(command) or len(command) != 3:
        raise ValueError("Not a single movement")
    pool = candidates(scene.items, scene.table)[OPS_BY_CODE[command[0]]][0]
    if command[1] not in pool:
        raise ValueError("Source not in the offered menu")
    return tuple(pool)


def paint(rgb, markers):
    """Keep the centre visible, including the printed labels on small packages."""
    if rgb.ndim != 3 or rgb.shape[2] != 3 or rgb.shape[0] != rgb.shape[1]:
        raise ValueError("Expected a square camera")
    n = 768
    output = Image.fromarray(rgb).resize((n, n), Image.Resampling.LANCZOS)
    font = ImageFont.truetype("DejaVuSans-Bold.ttf", 18)
    scale = n / rgb.shape[0]
    locations = {k: tuple(round(t * scale) for t in p.uv) for k, p in markers.items()}
    if any(not (0 <= x < n and 0 <= y < n) for x, y in locations.values()):
        raise ValueError("Unexposed marker")
    used = {}
    d = ImageDraw.Draw(output)
    for k, origin in locations.items():
        u, v = origin
        allowed = []
        for stretch in (35, 53, 76, 96):
            for dx, dy in (
                (-1, -1),
                (1, -1),
                (-1, 1),
                (1, 1),
                (-1, 0),
                (1, 0),
                (0, 1),
                (0, -1),
            ):
                target = (u + stretch * dx, v + stretch * dy)
                if min(target) < 16 or max(target) >= n - 16:
                    continue
                if any(dist(target, q) < 32 for q in used.values()):
                    continue
                if any(dist(target, q) < 28 for q in locations.values()):
                    continue
                allowed.append(target)
            if allowed:
                break
        if not allowed:
            raise ValueError("Ambiguous tag packing")
        at = used[k] = allowed[0]
        d.line((origin, at), fill="black", width=4)
        d.line((origin, at), fill="#ffdc56", width=2)
        d.ellipse((u - 3, v - 3, u + 3, v + 3), fill="#ffdc56", outline="#1d2125")
    for k, (x, y) in used.items():
        d.ellipse(
            (x - 14, y - 14, x + 14, y + 14), fill="#151b20", outline="white", width=2
        )
        d.text((x, y), k, font=font, anchor="mm", fill="white")
    f = BytesIO()
    output.save(f, format="PNG", compress_level=3)
    return f.getvalue()


def query(img, words, keys, alias):
    if (
        not keys
        or not words.strip()
        or len(set(keys)) != len(keys)
        or any(not re.fullmatch("[A-T]", k) for k in keys)
    ):
        raise ValueError("Invalid binding menu")
    options = (*keys, "X")
    grammar = "root ::= " + " | ".join(json.dumps(s) for s in options) + "\n"
    return dict(
        model=alias,
        temperature=0,
        seed=42,
        max_tokens=4,
        grammar=grammar,
        stream=True,
        stream_options=dict(include_usage=True),
        messages=[
            dict(role="system", content=GUIDE),
            dict(
                role="user",
                content=[
                    dict(
                        type="image_url",
                        image_url=dict(
                            url="data:image/png;base64,"
                            + b64encode(img).decode("ascii")
                        ),
                    ),
                    dict(
                        type="text",
                        text="Offered letters: "
                        + " ".join(options)
                        + "\nRequest: "
                        + words,
                    ),
                ],
            ),
        ],
    )


def panels(frame, hand, scene, command, words, alias):
    measured = survey(frame, hand, scene)
    picture = paint(frame.rgb, measured)
    enabled = available(scene, command)
    all_keys = tuple(measured)
    summary = dict(
        tags={k: v.dump() for k, v in measured.items()},
        enabled=list(enabled),
        original=list(scene.items),
        frame=frame.fingerprint,
        photo=sha256(picture).hexdigest(),
    )
    return summary, dict(
        limited=query(picture, words, enabled, alias),
        open=query(picture, words, all_keys, alias),
        cancel=query(picture, words + REVOKED, all_keys, alias),
    )
