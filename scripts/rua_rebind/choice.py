"""Choose a high-level revision using measured colour buttons and optionally RGB crops.

Do not infer the requested order from the instruction. A model picks the
operation and direction. Lexical checks may veto but cannot fix an answer.
"""

from dataclasses import dataclass
import math
import re

from rua_dojo.readout import swatch
from rua_reference_check import terms, conflict

DISPLAYS = ("tiles", "names", "current")
OPTIONS = {"B": "T", "T": "T", "U": "U", "H": "H"}
GUIDE = (
    "Select one action for a robot. The colours in References follow their spoken order. "
    "B = stack, user listed the bottom object first. "
    "T = stack, user listed the top object first. "
    "U = stack the listed objects in any order only if order is unspecified. "
    "H = lift and keep holding the only named object. "
    "X = stop, unsupported, missing or unclear object. Only one letter."
)


class Blocked(ValueError):
    """No unambiguous action can be grounded in this exposure."""


@dataclass(frozen=True)
class Program:
    operator: str
    refs: tuple


@dataclass(frozen=True)
class Menu:
    visible: dict
    sequence: tuple

    @classmethod
    def read(cls, items, words):
        if not items:
            raise Blocked("No buttons visible")
        line = " ".join(words.casefold().replace("-", " ").split())
        return cls({k: swatch(p.hue) for k, p in items.items()}, tuple(terms(line)))

    def text(self, words):
        return (
            "Visible buttons: "
            + ", ".join(self.visible.values())
            + "\nReferences: "
            + ", ".join(self.sequence)
            + "\nUser: "
            + words
        )

    def interpret(self, letter, words):
        if letter == "X":
            raise Blocked("Model abstained")
        if letter not in OPTIONS:
            raise Blocked("Invalid control")
        op = OPTIONS[letter]
        selection = self.sequence[::-1] if letter == "T" else self.sequence
        # Explicit Chinese endpoint pairs contain only a single matching
        # token in the older checker. Veto the wrong direction independently.
        compact = "".join(words.split())
        up = re.search(r"[从由](?:下[至到]上|低[至到]高|底[至到]顶|下往上)", compact)
        down = re.search(r"[从由](?:上[至到]下|高[至到]低|顶[至到]底|上往下)", compact)
        if (up and letter != "B") or (down and letter != "T"):
            raise Blocked("Revision rejected: direction")
        veto = conflict(words, list(self.visible.values()), [op, *selection])
        if veto:
            raise Blocked("Revision rejected: " + veto)
        aliases = {v: k for k, v in self.visible.items()}
        return Program(op, tuple(aliases[k] for k in selection))


def recall(words, prior, current):
    """Allow a prior proposal only on disappearance. Never authorize a grasp here.

    There must still be at least one spatial anchor. Any new, duplicated
    or shifted colour in the current view disallows recall. Actual motion
    always requires a complete, newly acquired set of matches.
    """
    named = terms(" ".join(words.casefold().replace("-", " ").split()))

    def labels(seen):
        return {swatch(r["hue"]): r for r in seen.values()}

    known, now = labels(prior), labels(current)
    if not now or len(now) != len(current) or len(known) != len(prior):
        return False
    if (
        not set(now) < set(known)
        or not set(named) <= set(known)
        or not set(named) - set(now)
    ):
        return False
    return all(
        math.dist(known[k]["xy"], p["xy"]) <= 0.015
        and abs(known[k]["width"] - p["width"]) <= 0.013
        and abs(known[k]["height"] - p["height"]) <= 0.015
        for k, p in now.items()
    )
