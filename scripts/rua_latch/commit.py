"""A single synchronized commit between the speech inbox and the local servo.

Audio decoding, controller work and camera acquisition must never hold this lock.
A proposal is not a command until this function returns a send timestamp and
the exact target to send. No transcript or fulfilment label can release it.
"""

from time import monotonic_ns

ARMS = ("poll", "commit")


class Latch:
    def __init__(self, mode):
        if mode not in ARMS:
            raise ValueError("Unknown comparison")
        self.mode = mode
        self.first = None

    def select(self, polled, unread, previous, candidate):
        if len(previous) != 7 or len(candidate) != 7:
            raise ValueError("Expected a full target")
        if self.first is None:
            if polled:
                self.first = "polled"
            elif self.mode == "commit" and unread:
                self.first = "late"
        return list(previous if self.first else candidate)

    def issue(self, channel, polled, previous, candidate):
        # Publisher timestamps onset under this very same lock.
        with channel.lock:
            if channel.error:
                raise channel.error
            pending = any(m[0] == "onset" for m in channel.inbox)
            chosen = self.select(polled, pending, previous, candidate)
            issued = monotonic_ns()
        return issued, pending, chosen
