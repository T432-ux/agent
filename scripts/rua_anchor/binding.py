"""Bind the starting sites once. Resolve both directions without task-specific logic."""

from dataclasses import replace
from rua_compose.program import compile_plan
from rua_layout.schedule import valid


def anchors(board):
    if not valid(board.state, len(board.pads)):
        raise ValueError("Invalid starting sites")
    # A vacant support keeps its digit. Occupied supports are referenced by
    # their original owner even after a temporary relocation.
    named = {chr(65 + i): pad for i, pad in enumerate(board.state)}
    named.update(
        {str(i + 1): i for i in range(len(board.pads)) if i not in board.state}
    )
    return named


def decode(board, text, *, inverse=False):
    if not isinstance(text, str) or text in ("X", "STOP"):
        raise ValueError("Abstention")
    lines = text.split("\n")
    if len(lines) != 3:
        raise ValueError("Incomplete description")
    sites = anchors(board)
    names = "ABCDE"[: len(board.state)]
    fields = lines[0].split(", ")
    if inverse:
        if len(fields) != len(sites):
            raise ValueError("Incomplete site list")
        places = [None] * len(sites)
        for (key, index), field in zip(sites.items(), fields, strict=True):
            if field[:-1] != f"At {key}=" or field[-1] not in names + "-":
                raise ValueError("Unknown occupant")
            places[index] = field[-1]
        lines[0] = ", ".join(f"{i + 1}={k}" for i, k in enumerate(places))
    else:
        if len(fields) != len(names):
            raise ValueError("Incomplete assignments")
        targets = []
        for key, field in zip(names, fields, strict=True):
            if field[:-1] != f"{key}->" or field[-1] not in sites:
                raise ValueError("Unknown destination")
            targets.append(f"{key}={sites[field[-1]] + 1}")
        lines[0] = ", ".join(targets)
    return compile_plan(board, "\n".join(lines), by_pad=inverse)


def intersect(a, b):
    """FREE permits any minimum-length program consistent with all obligations."""
    if a.positions != b.positions:
        raise ValueError("Different destinations")
    if a.signal != b.signal or a.confirmations != b.confirmations:
        raise ValueError("Different confirmation")
    if a.ordered and b.ordered and a.moves != b.moves:
        raise ValueError("Conflicting explicit orders")
    if a.ordered != b.ordered:
        ordered, free = (a, b) if a.ordered else (b, a)
        if len(ordered.moves) != len(free.moves):
            raise ValueError("Unconfirmed additional transfers")
        return replace(a, moves=ordered.moves, ordered=True)
    if a.moves != b.moves:
        raise ValueError("Inconsistent programs")
    return a


def reconcile(board, first, reading):
    try:
        return intersect(first, decode(board, reading, inverse=True)), None
    except ValueError as error:
        return None, str(error)
