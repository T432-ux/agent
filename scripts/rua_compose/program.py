"""Compile two independent descriptions into bounded, inspectable actions.

No prompts, task names or environment state are used during compilation.
All indices in the executable representation are zero based.
"""

from dataclasses import dataclass
from math import dist, isfinite
import re

from rua_layout.schedule import Move, route, valid


@dataclass(frozen=True)
class Program:
    positions: tuple
    signal: str
    frequency: str
    ordered: bool
    moves: tuple
    confirmations: tuple

    def receipt(self):
        return dict(
            goals=list(self.positions),
            signal=self.signal,
            frequency=self.frequency,
            ordered=self.ordered,
            moves=[vars(m) for m in self.moves],
            confirmations=list(self.confirmations),
        )


def explicit(steps, initial, target, centres):
    at = initial
    path = []
    visited = {at}
    for code in steps:
        if not re.fullmatch("[A-E][1-6]", code):
            raise ValueError("Invalid step")
        item, destination = ord(code[0]) - 65, int(code[1]) - 1
        if item >= len(at) or destination >= len(centres):
            raise ValueError("Unknown object or pad")
        move = Move(item, at[item], destination)
        if dist(centres[move.source], centres[destination]) < 0.065:
            raise ValueError("Insufficient separation")
        at = move.apply(at)
        if at in visited:
            raise ValueError("Cyclic order")
        visited.add(at)
        path.append(move)
    if at != target:
        raise ValueError("Order does not produce the requested goal")
    return tuple(path)


def compile_plan(board, text, *, by_pad=False):
    """Read object→pad or pad→object descriptions, including all obligations."""
    state = board.state
    centres = board.centres()
    n = len(board.pads)
    if (
        not valid(state, n)
        or len(centres) != n
        or any(len(p) != 2 or not all(map(isfinite, p)) for p in centres)
    ):
        raise ValueError("Invalid measured supports")
    if not isinstance(text, str) or text in ("X", "STOP"):
        raise ValueError("Abstention")
    lines = text.split("\n")
    if len(lines) != 3 or not lines[2].startswith("Order: "):
        raise ValueError("Incomplete request")
    cells = lines[0].split(", ")
    ids = "ABCDE"[: len(state)]
    if by_pad:
        if len(cells) != n or any(
            not re.fullmatch(f"{i}=[A-E-]", cell) for i, cell in enumerate(cells, 1)
        ):
            raise ValueError("Invalid pad list")
        occupants = "".join(cell[-1] for cell in cells)
        if sorted(occupants) != sorted(ids + "-" * (n - len(ids))):
            raise ValueError("Missing or repeated occupant")
        target = tuple(occupants.index(k) for k in ids)
    else:
        if len(cells) != len(ids) or any(
            not re.fullmatch(f"{k}=[1-6]", cell)
            for k, cell in zip(ids, cells, strict=True)
        ):
            raise ValueError("Invalid object list")
        target = tuple(int(cell[-1]) - 1 for cell in cells)
    if not valid(target, n) or target == state:
        raise ValueError("Invalid or redundant goal")
    if lines[1] == "Button: NONE":
        kind, key = "NONE", "-"
    else:
        match = re.fullmatch("Button: (EACH|FINAL) ([J-Z])", lines[1])
        if not match or match[2] not in board.switches:
            raise ValueError("Unsupported confirmation")
        kind, key = match.groups()
    order = lines[2][7:]
    ordered = order != "FREE"
    if not ordered:
        moves = route(state, target, centres)
    else:
        steps = order.split(" ")
        if not 1 <= len(steps) <= 8:
            raise ValueError("Too many transfers")
        moves = explicit(steps, state, target, centres)
    if kind == "NONE":
        confirmations = ()
    elif kind == "EACH":
        confirmations = tuple(range(len(moves)))
    else:
        confirmations = (len(moves) - 1,)
    return Program(target, key, kind, ordered, moves, confirmations)


def compare(board, plan, text):
    try:
        other = compile_plan(board, text, by_pad=True)
    except ValueError as error:
        return str(error)
    if other.positions != plan.positions:
        return "Different destinations"
    if other.signal != plan.signal or other.confirmations != plan.confirmations:
        return "Different confirmation"
    if other.ordered != plan.ordered or other.moves != plan.moves:
        return "Different ordering"
    return None
