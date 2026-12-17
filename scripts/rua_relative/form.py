"""Readable menu over measured objects. No knowledge of layouts or task names."""

import re

from .language import packet
from .plan import parse

DIRECTIONS = {"right": "R", "left": "L", "above": "U", "below": "D"}
FIELDS = (
    "Choose motions using the white letters in dark boxes over each object. The bottom row "
    "shows the same objects enlarged. Use one line per move in the order requested.\n"
    "MOVE <object> <direction> <centimetres> FROM <reference>\n"
    "Use right, left, above (up on screen), below (down on screen). FROM self means a change "
    "from its own position. FROM last means relative to the last object moved. FROM a letter "
    "means relative to that object. References use the current measured centres. Use original IDs.\n"
    "Example: move H right 13 cm then place F 20 cm above the one just moved.\n"
    "MOVE H right 13 FROM self\nMOVE F above 20 FROM last\n"
    "Example: place G 12 cm left of F.\nMOVE G left 12 FROM F\n"
    "Return all the steps, even if only the final step changed. For a pause, cancellation, "
    "ambiguity or impossible request, return only STOP."
)


def description(hue):
    """Coarse names for saturated patches in the camera HSV space, in degrees."""
    degrees = hue * 2
    if not 0 <= degrees < 360:
        raise ValueError("Invalid measured hue")
    for end, word in (
        (17, "red"),
        (43, "orange"),
        (74, "yellow"),
        (162, "green"),
        (201, "cyan"),
        (252, "blue"),
        (298, "purple"),
        (346, "pink"),
        (360, "red"),
    ):
        if degrees < end:
            return word


def request(shot, word, alias, *, style, update="", previous="", done=0):
    if style in ("panel", "frame"):
        return packet(
            shot, word, alias, style=style, update=update, previous=previous, done=done
        )
    if style not in ("form", "names"):
        raise ValueError("Unsupported presentation")
    params, image = packet(
        shot, word, alias, update=update, previous=previous, done=done
    )
    labels = {k: v for k, v in shot.regions.items() if v.kind == "piece"}
    params["messages"][0]["content"] = FIELDS
    message = params["messages"][1]["content"][1]
    _, text = message["text"].split("\n", 1)
    if style == "names":
        colors = ", ".join(
            f"{k} looks {description(region.hue)}" for k, region in labels.items()
        )
        text = f"Approximate camera colours: {colors}.\n{text}"
    message["text"] = text
    params["grammar"] = (
        'root ::= "STOP" | move ("\\n" move)? ("\\n" move)? ("\\n" move)?\n'
        'move ::= "MOVE " id " " ("right" | "left" | "above" | "below") " " distance " FROM " (id | "self" | "last")\n'
        f"id ::= [{''.join(labels)}]\n"
        'distance ::= [89] | [12] [0-9] | "30"\n'
    )
    params["max_tokens"] = 72
    return params, image


def compact(raw, style, labels):
    if style in ("panel", "frame"):
        parse(raw, labels)
        return raw
    if style not in ("form", "names"):
        raise ValueError("Unknown input style")
    if raw == "STOP":
        return "X"
    items = []
    for row in raw.split("\n"):
        m = re.fullmatch(
            r"MOVE ([A-H]) (right|left|above|below) ([89]|[12][0-9]|30) FROM (self|last|[A-H])",
            row,
        )
        if m is None:
            raise ValueError("Invalid move fields")
        piece, direction, cm, landmark = m.groups()
        if landmark == "self":
            landmark = piece
        elif landmark == "last":
            if not items:
                raise ValueError("There has been no previous placement")
            landmark = items[-1][0]
        items.append(f"{piece}{landmark}{DIRECTIONS[direction]}{int(cm):02d}")
    text = "".join(items)
    parse(text, labels)
    return text
