"""Enumerate short, legal transfers from visible vacancies. No task or text access."""

from collections import deque
from dataclasses import dataclass
from math import dist, isfinite

from rua_anchor.binding import anchors
from rua_layout.schedule import Move


@dataclass(frozen=True)
class Option:
    moves: tuple
    final: tuple


def options(board):
    """Keep all shortest paths to each changed occupancy, including alternate orders.

    If the complete list would be too large, use the general assignment
    interface instead of silently dropping alternatives.
    """
    initial = board.state
    centres = board.centres()
    n = len(anchors(board))
    if len(centres) != n or any(
        len(c) != 2 or not all(map(isfinite, c)) for c in centres
    ):
        raise ValueError("Invalid pad geometry")
    queue = deque([Option((), initial)])
    depth = {initial: 0}
    choices = []
    while queue:
        current = queue.popleft()
        if len(current.moves) == 8:
            continue
        for item, source in enumerate(current.final):
            for dest in range(n):
                if (
                    dest in current.final
                    or dist(centres[source], centres[dest]) < 0.065
                ):
                    continue
                move = Move(item, source, dest)
                after = move.apply(current.final)
                steps = len(current.moves) + 1
                if depth.get(after, steps) < steps:
                    continue
                depth[after] = steps
                option = Option(current.moves + (move,), after)
                queue.append(option)
                choices.append(option)
                if len(choices) > 12:
                    return ()
    return tuple(choices)


def sequence(path):
    return " ".join(f"{chr(65 + m.item)}{m.destination + 1}" for m in path)


def description(board, final):
    """Translate the net permutation into a plain-language menu label."""
    before = board.state
    changed = [k for k, (i, j) in enumerate(zip(before, final, strict=True)) if i != j]
    if len(changed) == 2:
        i, j = changed
        if final[i] == before[j] and final[j] == before[i]:
            return f"exchange {chr(65 + i)} and {chr(65 + j)}, leaving the spare empty"
    result = []
    for i in changed:
        place = final[i]
        dest = (
            f"the former site of {chr(65 + before.index(place))}"
            if place in before
            else f"empty pad {place + 1}"
        )
        result.append(f"{chr(65 + i)} to {dest}")
    return ("only " if len(changed) == 1 else "") + ", ".join(result)


def slate(board, *, inverse):
    choices = options(board)
    if inverse:
        # The verifier can accept any shortest order for a goal, or constrain
        # the complete ordering, without seeing the first selected card.
        cards = {}
        for i, goal in enumerate(sorted({p.final for p in choices}, reverse=True)):
            paths = [p for p in choices if p.final == goal]
            if len(paths) > 1:
                cards[chr(65 + len(cards))] = Option((), goal)
            for path in reversed(paths):
                cards[chr(65 + len(cards))] = path
        return cards
    return {str(i + 1): v for i, v in enumerate(choices)}


def expand(board, answer, *, inverse):
    if answer == "X":
        return "STOP"
    cards = slate(board, inverse=inverse)
    parts = answer.split(" ")
    if len(parts) != 2 or parts[0] not in cards:
        raise ValueError("Unknown choice")
    opt, signal = cards[parts[0]], parts[1]
    if signal == "-":
        button = "NONE"
    elif len(signal) == 2 and signal[0] in "EF" and signal[1] in board.switches:
        button = ("EACH " if signal[0] == "E" else "FINAL ") + signal[1]
    else:
        raise ValueError("Unknown confirmation")
    sites = anchors(board)
    if inverse:
        occupants = {v: chr(65 + k) for k, v in enumerate(opt.final)}
        fields = [f"At {k}={occupants.get(i, '-')}" for k, i in sites.items()]
    else:
        names = {i: k for k, i in sites.items()}
        fields = [f"{chr(65 + j)}->{names[dest]}" for j, dest in enumerate(opt.final)]
    return (
        ", ".join(fields)
        + "\nButton: "
        + button
        + "\nOrder: "
        + (sequence(opt.moves) or "FREE")
    )
