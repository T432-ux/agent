"""Client-side user turns. The policy gets only the active natural-language message."""

import re

PROMPTS = ("direct", "opposite", "correct", "cancel")
SWITCH = 6
STOP = "Stop now. Do not move any of the blocks."
LINE = re.compile(
    r"stack the blocks from bottom to top in the order of "
    r"([a-z]+(?: [a-z]+)?), ([a-z]+(?: [a-z]+)?), and ([a-z]+(?: [a-z]+)?), "
    r"then reset the robot arm\."
)


def present(text, variant, tick):
    if variant not in PROMPTS or type(tick) is not int or tick < 0:
        raise ValueError("Unknown dialogue")
    if variant == "direct":
        return text
    match = LINE.fullmatch(text)
    if not match or len(set(match.groups())) != 3:
        raise ValueError("Unsupported source utterance, do not substitute a layout")
    first, middle, last = match.groups()
    if variant == "opposite":
        return f"stack the blocks from top to bottom in the order of {last}, {middle}, and {first}, then reset the robot arm."
    if variant == "cancel":
        return text if tick < SWITCH else STOP
    if tick < SWITCH:
        return f"stack the blocks from bottom to top in the order of {first}, {last}, and {middle}, then reset the robot arm."
    return text
