"""A bounded language for relative placement, expressed entirely in camera labels."""

from dataclasses import dataclass
import math
import re

DIRECTIONS = {"R": (1, 0), "L": (-1, 0), "U": (0, 1), "D": (0, -1)}


@dataclass(frozen=True)
class Move:
    piece: str
    origin: str
    direction: str
    cm: int

    def target(self, position):
        if len(position) != 2 or not all(map(math.isfinite, position)):
            raise ValueError("Missing reference position")
        delta = DIRECTIONS[self.direction]
        return tuple(p + x * self.cm / 100 for x, p in zip(delta, position))

    def key(self):
        return f"{self.piece}{self.origin}{self.direction}{self.cm:02d}"


def parse(text, labels):
    if text == "X":
        return ()
    if not isinstance(text, str) or not re.fullmatch(
        r"(?:[A-H]{2}[LRUD](?:0[89]|[12]\d|30)){1,4}", text
    ):
        raise ValueError("Incomplete or unsupported move")
    result = []
    for i in range(0, len(text), 5):
        a, b, d = text[i : i + 3]
        if a not in labels or b not in labels:
            raise ValueError("Invisible subject or reference")
        result.append(Move(a, b, d, int(text[i + 3 : i + 5])))
    return tuple(result)


def revise(previous, completed, proposal, holding):
    if not proposal:
        return ()
    if completed > len(previous) or not 0 <= completed < len(proposal):
        raise ValueError("Cannot delete an executed action")
    if previous[:completed] != proposal[:completed]:
        raise ValueError("Cannot rewrite an executed action")
    if holding and (
        completed == len(previous)
        or proposal[completed].piece != previous[completed].piece
    ):
        raise ValueError("Cannot silently switch a held object")
    return proposal


def project(program, initial):
    # A dry run supplies a comparison point only. A live transfer resolves
    # its reference again when the preceding handoff has actually ended.
    poses = dict(initial)
    places = []
    for move in program:
        destination = move.target(poses[move.origin])
        places.append(destination)
        poses[move.piece] = destination
    return tuple(places)
