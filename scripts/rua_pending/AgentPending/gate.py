"""Single-outstanding-request gate for the synchronous local simulator client.

A separate input thread can revoke an in-flight decision without waiting for
the model. Closing is terminal. This never retracts an action already sent.
"""

from threading import Lock
from time import monotonic_ns


class InputGate:
    def __init__(self, initial):
        if not isinstance(initial, str) or not initial.strip():
            raise ValueError("Missing initial instruction")
        self.lock = Lock()
        self.words = initial
        self.generation = 0
        self.pending = None
        self.sequence = 0

    def publish(self, words):
        if words is not None and (not isinstance(words, str) or not words.strip()):
            raise ValueError("Send a new instruction or an explicit cancellation")
        with self.lock:
            if self.words is None:
                raise RuntimeError("Cancelled session")
            self.words = words
            self.generation += 1
            return self.generation, monotonic_ns()

    def begin(self):
        with self.lock:
            if self.pending is not None or self.words is None:
                raise RuntimeError("Busy or cancelled")
            self.sequence += 1
            self.pending = (self.sequence, self.generation)
            return self.pending, self.words

    def deliver(self, ticket, dispatch):
        """Check at the action boundary, never while holding a model connection."""
        with self.lock:
            if self.pending is None or self.pending != ticket:
                raise RuntimeError("Invalid or already consumed decision")
            self.pending = None
            if ticket[1] != self.generation or self.words is None:
                return False
            dispatch()
            return True


def hands_open(state):
    """Restrict this simulated restart experiment to continuous open-gripper motion."""
    return all(
        len(v := state[s + "_ee_joint_state"]) == 1 and 0.98 <= float(v[0]) <= 1.02
        for s in ("left", "right")
    )
