"""Issue only labels attached to measured areas in the latest view."""

import re

from rua_dojo.arm import Blocked
from rua_dojo.consistency import validate
from rua_dojo.intent import parse, packet as buttons
from rua_panel.menu import answer

NUMBERS = {"two": 2, "three": 3, "four": 4, "2": 2, "3": 3, "4": 4}


def packet(rgb, items, words, model, style="menu"):
    if style not in ("menu", "review"):
        raise ValueError("Unknown view")
    request, pic = buttons(rgb, items, words, model, style="tags")
    request["messages"][0]["content"] += (
        " Select only the labelled solid graspable parts shown in this current view. "
        "Use U followed by the matching labels if the stack has no required order. "
        "All objects required by a number in the instruction must be present. "
        "For a numbered order, read the labels on the picture rather than guessing from left to right."
    )
    if style == "review":
        request["messages"][0]["content"] += (
            " The first choice violated a local precondition. Reread the whole request. "
            "Check the tool, number of distinct items and any requested direction. Decline if necessary."
        )
    return request, pic


def decide(rgb, items, words, model):
    return answer(packet(rgb, items, words, model), model)


def review(rgb, items, words, model):
    return answer(packet(rgb, items, words, model, "review"), model)


def checked(text, items, words, mode):
    cmd = validate(parse(text, items), items, words)
    if mode == "H" and cmd.operator == "H":
        return cmd
    if mode != "S" or cmd.operator not in ("T", "U"):
        raise Blocked("Operation differs from the selected menu")
    # Veto, never fill in, conflicting cardinalities. Units, quantities
    # of repeated actions and multiple clauses need separate interpretation.
    counts = re.findall(
        r"\b(two|three|four|[234])\b(?!\s*(?:cm|mm|m|times)\b)", words.lower()
    )
    if len(counts) == 1 and NUMBERS[counts[0]] != len(cmd.refs):
        raise Blocked("Requested cardinality does not match the selected parts")
    if cmd.operator == "U" and re.search(
        r"\b(?:order|first|last|bottom|top|above|below|before|after)\b", words.lower()
    ):
        raise Blocked("Cannot discard a possible ordering constraint")
    return cmd
