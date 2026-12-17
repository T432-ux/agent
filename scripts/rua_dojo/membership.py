"""Eliminate duplicates and omissions without deciding a tower's order."""

from itertools import permutations
import re

from .menu import buttons


def constrain(params, items, words):
    """For an explicitly enumerated set, retain all permutations.

    Keep the alternatives to lift, decline or choose an order-free task.
    Single names, repeated colours, disjunction and negation keep the
    unconstrained menu. Membership never chooses the ordering.
    """
    names = sorted(buttons(items))
    if not (2 <= len(names) <= 4) or any("-" in n for n in names):
        return False
    words = words.lower()
    if re.search(
        r"\b(not|except|without|or|ignore|skip|avoid|leave|exclude|only|instead)\b",
        words,
    ):
        return False
    if any(len(re.findall(r"\b" + re.escape(k) + r"\b", words)) != 1 for k in names):
        return False
    grammar = params["grammar"]
    rest = grammar.split("\n", 1)[1]
    allowed = " | ".join('" ' + " ".join(order) + '"' for order in permutations(names))
    params["grammar"] = (
        'root ::= "X" | "H" button | [TU] choice\nchoice ::= ' + allowed + "\n" + rest
    )
    params["messages"][0]["content"] += (
        " If stacking, include each named object exactly once. Check the required order."
    )
    return True
