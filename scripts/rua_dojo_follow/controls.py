"""An optional edit to the proposed program, grounded in the measured buttons.

Reading the reference list never picks a direction or an operation. The model
can choose either direction, another explicit permutation or abstention.
"""

import re
from rua_dojo.arm import Blocked
from rua_dojo.intent import packet as first_packet, parse, Program
from rua_dojo.menu import buttons
from rua_dojo.readout import WHEEL


def mentioned(items, words):
    text = words.lower()
    if re.search(
        r"\b(not|no|except|without|or|ignore|skip|rather|leave|exclude|avoid|only|instead|before|after)\b",
        text,
    ):
        return ()
    # Button tokens use hyphens. Match their spoken forms without erasing
    # the suffix that disambiguates multiple buttons of the same colour.
    keys = {name.replace("-", " "): key for name, key in buttons(items).items()}
    names = re.findall(
        r"\b(?:"
        + "|".join(re.escape(x) for x in sorted(WHEEL, key=len, reverse=True))
        + r")\b",
        text,
    )
    if (
        not 2 <= len(names) <= 4
        or set(names) != set(keys)
        or len(names) != len(set(names))
    ):
        return ()
    return tuple(keys[n] for n in names)


def decode(text, items, words):
    if text not in ("KEEP", "FLIP"):
        return parse(text, items)
    refs = mentioned(items, words)
    if not refs:
        raise Blocked("No unique list to apply an order edit")
    return Program("T", refs if text == "KEEP" else refs[::-1])


def packet(rgb, items, words, profile, style="menu"):
    if style == "menu":
        return first_packet(rgb, items, words, profile)
    if style != "review":
        raise ValueError("Unknown stage")
    refs = mentioned(items, words)
    if not refs:
        return first_packet(rgb, items, words, profile, style="tags")
    params, photo = first_packet(rgb, items, words, profile)
    names = {v: k for k, v in buttons(items).items()}
    series = ", ".join(names[k] for k in refs)
    params["messages"][0]["content"] = (
        "Review an action against the picture and the original instruction. "
        "The first proposal conflicted with the named objects. "
        "For a stack the order of actions must start at the BASE and end at the TOP. "
        "KEEP stacks all listed items from first to last as they were mentioned. "
        "FLIP stacks all of them from last to first as they were mentioned. "
        "You may also give T and individual button names from base to top. "
        "Use U and names if order is irrelevant, H and one name to lift only, X for ambiguity or missing evidence. "
        "Return just the command."
    )
    params["messages"][1]["content"][-1]["text"] += (
        "\nOrder in which the objects were mentioned: "
        + series
        + ".\nWhich control implements the requested order?"
    )
    params["grammar"] = params["grammar"].replace(
        "root ::= ", 'root ::= "KEEP" | "FLIP" | ', 1
    )
    return params, photo


def review(rgb, items, words, profile):
    from rua_stream.decide import complete

    request, photo = packet(rgb, items, words, profile, style="review")
    return dict(image_sha256=photo, **complete(request, profile))
