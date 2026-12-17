"""Turn a goal assignment into transfers that require a visible vacancy.

Objects retain their episode-local identities after they move. Positions in a
state correspond to the same objects throughout. No task names or layouts are
used here. A digit is a destination label, not a motor action.
"""

from dataclasses import dataclass
from heapq import heappop, heappush
from math import dist, isfinite


@dataclass(frozen=True)
class Goal:
    positions: tuple
    signal: str


@dataclass(frozen=True)
class Move:
    item: int
    source: int
    destination: int

    def apply(self, state):
        if (
            not 0 <= self.item < len(state)
            or state[self.item] != self.source
            or self.destination in state
        ):
            raise ValueError("Move requires a matching source and a vacancy")
        return state[: self.item] + (self.destination,) + state[self.item + 1 :]


def valid(state, n):
    return (
        isinstance(state, tuple)
        and 0 < len(state) < n <= 6
        and len(set(state)) == len(state)
        and all(type(i) is int and 0 <= i < n for i in state)
    )


def parse(text, state, n, controls):
    if not valid(state, n):
        raise ValueError("No unambiguous initial arrangement")
    if text == "X":
        raise ValueError("Model abstained")
    if (
        not isinstance(text, str)
        or len(text) != len(state) + 1
        or not all(x in "123456" for x in text[:-1])
    ):
        raise ValueError(
            "Expected one destination per object and a confirmation choice"
        )
    positions = tuple(int(c) - 1 for c in text[:-1])
    if not valid(positions, n) or positions == state:
        raise ValueError("Goal is missing, redundant or not one-to-one")
    if text[-1] != "-" and text[-1] not in controls:
        raise ValueError("Unknown confirmation control")
    return Goal(positions, text[-1])


def route(state, goal, centres, *, limit=8):
    n = len(centres)
    if not valid(state, n) or not valid(goal, n) or len(state) != len(goal):
        raise ValueError("Unsupported assignment")
    if any(len(x) != 2 or not all(isfinite(y) for y in x) for x in centres):
        raise ValueError("Invalid pad coordinates")
    distances = [[dist(a, b) for b in centres] for a in centres]
    # First minimise changes of occupancy, then cumulative lateral travel.
    # An arm must lift clear of the board before each lateral transfer.
    start = (0, 0.0)
    best = {state: start}
    todo = [(*start, state, ())]
    while todo:
        count, length, at, path = heappop(todo)
        if best[at] != (count, length):
            continue
        if at == goal:
            return path
        if count >= limit:
            continue
        for vacant in range(n):
            if vacant in at:
                continue
            for item, source in enumerate(at):
                travel = distances[source][vacant]
                if travel < 0.065:
                    continue
                step = Move(item, source, vacant)
                after = step.apply(at)
                cost = (count + 1, length + travel)
                if after not in best or cost < best[after]:
                    best[after] = cost
                    heappush(todo, (*cost, after, path + (step,)))
    raise ValueError("No bounded sequence of single-object transfers")
