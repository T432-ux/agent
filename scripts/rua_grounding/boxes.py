"""Seek a small number of candidate regions before using measured three-dimensional contacts."""

from base64 import b64encode
from io import BytesIO
from hashlib import sha256
import json
from math import dist

from PIL import Image

from rua_dojo.arm import Blocked
from rua_panel.menu import answer, packet as original


GRAMMAR = """root ::= "[]" | "[" box ("," box ("," box ("," box)?)?)? "]"
box ::= "[" coord "," coord "," coord "," coord "]"
coord ::= "0" | [1-9] [0-9]? [0-9]? | "1000"
"""


def packet(rgb, words, model, skill):
    data, _ = original(rgb, words, model)
    if skill == "S":
        target = (
            "Locate all the individual movable cube blocks the user wants stacked. "
            "Select complete, compact blocks resting on the table. Do not include printed "
            "squares, shadows, blocks attached to another object, packaging or larger props. "
            "Texture and colour can differ between blocks. "
        )
    elif skill == "H":
        target = (
            "Locate the one complete loose object to be lifted, including any handle. "
            "Give only one box. Ignore the robot hands. "
        )
    else:
        raise ValueError("Only a solid-object proposal")
    system = (
        "You are a visual grounding assistant. "
        + target
        + "Return tight bounding boxes in the full photo, in JSON array form "
        "[[x_min,y_min,x_max,y_max],...]. Coordinates are integers normalized from 0 to 1000, "
        "with the origin at the top left of the full image. List from left to right. "
        "If the requested objects cannot be identified, answer []."
    )
    photo = Image.fromarray(rgb).resize((960, 720), Image.Resampling.LANCZOS)
    buf = BytesIO()
    photo.save(buf, format="PNG")
    raw = buf.getvalue()
    data["messages"][0]["content"] = system
    data["messages"][1]["content"][0]["image_url"]["url"] = (
        "data:image/png;base64," + b64encode(raw).decode()
    )
    data.update(grammar=GRAMMAR, max_tokens=110)
    return data, sha256(raw).hexdigest()


def propose(rgb, words, model, skill):
    return answer(packet(rgb, words, model, skill), model)


def read(text, skill):
    try:
        raw = json.loads(text)
    except (ValueError, TypeError) as exc:
        raise Blocked("Malformed grounding response") from exc
    if not isinstance(raw, list) or not (
        (skill == "S" and 2 <= len(raw) <= 4) or (skill == "H" and len(raw) == 1)
    ):
        raise Blocked("Unresolved set of solid objects")
    result = []
    for box in raw:
        if (
            not isinstance(box, list)
            or len(box) != 4
            or not all(type(v) is int and 0 <= v <= 1000 for v in box)
        ):
            raise Blocked("Invalid normalized proposal")
        a, b, c, d = box
        w, h = (c - a) * 0.64, (d - b) * 0.48
        x, y = (a + c) * 0.32, (b + d) * 0.24
        if not 5 <= min(w, h) or not 12 < x < 628 or not 65 < y < 393:
            raise Blocked("No interior box")
        if skill == "S" and (max(w, h) > 78 or min(w, h) < 0.40 * max(w, h)):
            raise Blocked("No cube-sized image support")
        if skill == "H" and max(w, h) > 260:
            raise Blocked("Target too large for survey")
        if any(dist((x, y), p[:2]) < 0.60 * max(w, h, p[2], p[3]) for p in result):
            raise Blocked("Overlapping region proposals")
        result.append((x, y, w, h))
    return sorted(result)
