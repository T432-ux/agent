"""Veto contradictory ordered proposals, without synthesizing any moves.

Use only an unambiguous ordered list in the user's sentence. An alternative
must come from a second model call on the original observed image. No label,
coordinate or item from an evaluator enters this module.
"""

import re
from .arm import Blocked
from .readout import WHEEL, swatch
from .intent import packet


def contradiction(command, items, instruction):
    line = instruction.lower()
    if re.search(r"\b(except|without|not|ignore|or|instead|avoid|skip)\b", line):
        return False
    order = re.findall(r"\b(bottom|top)\b", line)
    if order not in (["bottom", "top"], ["top", "bottom"]):
        return False
    colours = re.findall(
        r"\b(?:" + "|".join(sorted(WHEEL, key=len, reverse=True)) + r")\b", line
    )
    if len(colours) < 2 or len(set(colours)) != len(colours):
        return False
    if order[0] == "top":
        colours.reverse()
    observed = [swatch(items[k].hue) for k in command.refs]
    return command.operator != "T" or colours != observed


def review(rgb, items, instruction, deployment):
    from rua_stream.decide import complete

    params, photo = packet(rgb, items, instruction, deployment, style="tags")
    return dict(image_sha256=photo, **complete(params, deployment))


def validate(command, items, instruction):
    if contradiction(command, items, instruction):
        raise Blocked("Ordered proposal contradicts observed labels")
    return command
