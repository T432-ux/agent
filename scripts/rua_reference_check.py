"""Detect explicit mismatches in a proposed colour reference. Never create a command.

Partial lexical checks are limited to supported colour terms and clear axes.
The caller must still check visibility, contact and execution separately.
"""

import re
from rua_dojo.readout import WHEEL

ZH = {
    "红色": "red",
    "橙色": "orange",
    "黄色": "yellow",
    "黄绿色": "chartreuse",
    "绿色": "green",
    "春绿色": "spring green",
    "青色": "cyan",
    "天蓝色": "azure",
    "蓝色": "blue",
    "紫罗兰色": "violet",
    "品红色": "magenta",
    "玫红色": "rose",
    # Keep unsupported compounds intact so that a suffix cannot select a button.
    "粉红色": "pink",
    "粉色": "pink",
    "红棕色": "auburn",
    "棕色": "brown",
    "褐色": "brown",
    "橘红色": "vermilion",
    "灰色": "gray",
    "黑色": "black",
    "白色": "white",
    "深蓝色": "navy",
    "浅蓝色": "light blue",
    "紫色": "purple",
    "紫红色": "purple red",
    "米黄色": "beige",
    "金色": "gold",
    "银色": "silver",
}
STOP = re.compile(
    r"\b(?:cancel|stop|pause|never|abort|wait|don't|do not)\b|取消|停止|暂停|不要|别动|中止"
)
SCOPE = re.compile(
    r"\b(?:instead|except|without|not|or|ignore|exclude|avoid|unless|skip|rather)\b"
    r"|除了|或者|排除|改为|而非|忽略"
)
COLOUR = re.compile(
    r"\b(?:"
    + "|".join(
        re.escape(x)
        for x in sorted(set(WHEEL).union(ZH.values()), key=lambda x: (-len(x), x))
    )
    + r")\b|"
    + "|".join(sorted(ZH, key=len, reverse=True))
)
SINGLE = re.compile(r"\b(?:hold|lift|pick up|grab)\b|拿起|提起|举起|夹起")
AXIS = re.compile(
    r"\b(?:bottom|base|table|lowest|top|highest|upward[s]?|downward[s]?|ascending|descending)\b"
    r"|从下|从上|由低|由高|底|顶|向上|向下|升序|降序"
)
UP = {"bottom", "base", "table", "lowest", "从下", "由低", "底"}
DOWN = {"top", "highest", "从上", "由高", "顶"}
RISE = {"upward", "upwards", "ascending", "向上", "升序"}


def terms(words):
    return [ZH.get(c, c) for c in COLOUR.findall(words)]


def direction(line):
    """Require explicit endpoints or unambiguous increasing/decreasing language."""
    axis = AXIS.findall(line)
    sides = [v in UP for v in axis if v in UP or v in DOWN]
    signs = {v in RISE for v in axis if v not in UP and v not in DOWN}
    if len(sides) == 2 and sides[0] != sides[1]:
        signs.add(sides[0])
    elif len(sides) == 1 and signs:
        signs.add(sides[0])
    elif sides:
        return None
    return signs.pop() if len(signs) == 1 else None


def conflict(words, visible, selection):
    """Return a reason to veto, or None. No fallback selection and no ranking."""
    if list(selection) == ["X"]:
        return None
    if not selection or selection[0] not in ("H", "T", "U"):
        return "operation"
    line = " ".join(words.casefold().replace("-", " ").split())
    if STOP.search(line):
        return "stop"
    if SCOPE.search(line):
        return "scope"
    op, *chosen = selection
    if (op == "H" and len(chosen) != 1) or (op != "H" and not 2 <= len(chosen) <= 4):
        return "arity"
    if (
        not chosen
        or any(visible.count(name) != 1 for name in chosen)
        or len(set(chosen)) != len(chosen)
    ):
        return "ambiguous visual reference"
    # A command can follow a descriptive inventory in the same turn.
    start = SINGLE.search(line)
    if start:
        requested = terms(line[start.end() :])
        if len(requested) == 1:
            if op != "H" or chosen != requested:
                return "single reference"
            return None
    named = terms(line)
    if not named:
        return None
    if len(set(named)) != len(named):
        return "scope"
    if set(named) != set(chosen):
        return "reference set"
    if len(named) > 1:
        sign = direction(line)
        if sign is not None and (
            op != "T" or (chosen if sign else chosen[::-1]) != named
        ):
            return "direction"
    return None
