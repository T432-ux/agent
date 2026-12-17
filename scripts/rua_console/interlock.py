"""Final one-step admission for the local simulators, independent of the planners."""

import time
import numpy as np

from world import HOME, LO, HI


def hold(actual, previous):
    # Never start a new closure or release because of a pending interruption.
    # Maintain an already established gripping force when a load is held.
    goal = np.clip(actual, LO, HI)
    if previous[-1] <= 0.009 and actual[-1] >= 0.014:
        goal[-1] = previous[-1]
    return goal


class Output:
    def __init__(self):
        self.previous = np.asarray(HOME, dtype=float).copy()
        self.blocked = 0

    def step(self, bus, world, candidate, *, automated):
        """Enqueue and publish use one ordering. No rendering, inference or I/O under the lock."""
        with bus.lock:
            pending = next(
                (
                    item
                    for item in bus.inbox
                    if automated
                    or item[0] == "text"
                    or (item[0] == "key" and item[1] in ("stop", "reset"))
                ),
                None,
            )
            blocked = pending is not None or bus.closed.is_set()
            if blocked:
                candidate = hold(world.read(), self.previous)
                self.blocked += 1
            command = np.array(candidate, dtype=float, copy=True)
            issued = time.monotonic_ns()
            world.step(command)
            self.previous = command.copy()
        return command, blocked, issued
