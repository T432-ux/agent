"""Check explicit role descriptions across edits without selecting any references."""

from collections import defaultdict
import re

from gpt_g1.agent_policy import _appearances, _positive_clauses

# Deliberately abstain from parsing alternatives, quantities, paths, and
# multiple choices in a single role. An untyped new color invalidates memory.
UNCLEAR = re.compile(
    r"\b(?:either|or|first|second|both|then|except|other|another|instead of|not|never)\b"
    r"|或|先|再|另一个|不要|除了|然后|都要"
)


def requirements(messages):
    """Return last unambiguous positive color per role for one transfer."""
    current = {}
    for message in messages:
        raw = re.sub(r"\btray\b", "container", message, flags=re.I).replace(
            "托盘", "容器"
        )
        text = _positive_clauses(raw)
        if UNCLEAR.search(text):
            current.clear()
            continue
        found = defaultdict(set)
        for color, role in _appearances(text):
            found[role].add(color)
        if None in found:
            current.clear()
            continue
        for role, colors in found.items():
            if len(colors) == 1:
                current[role] = next(iter(colors))
            else:
                current.pop(role, None)
    return current


def compare(messages, selected):
    """Only reject; the local check cannot propose a substitute."""
    required = requirements(messages)
    for patch in selected:
        role = patch["role"]
        demand = required.get(role)
        if demand is not None and patch["color_hint"] != demand:
            return dict(
                selected=selected,
                conflict=dict(
                    code="unmatched_appearance"
                    if patch["color_hint"]
                    else "uncertain_color",
                    role=role,
                    expected=demand,
                    measured=patch["color_hint"],
                ),
            )
    return None
