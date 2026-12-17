"""Coalesce visual work while language changes. No simulator access in the worker."""

from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from threading import Condition
from time import monotonic_ns

import numpy as np

from rua_observe.current import Exposure, prepare


class Replaced(RuntimeError):
    """This frame is already obsolete. It cannot be promoted to a proposal."""


class Interruptible(Exposure):
    """Release the single worker between geometric passes, never midway through a kernel."""

    def __init__(self, frame, active):
        super().__init__(frame)
        self._active = active

    def points(self):
        if not self._active():
            raise Replaced()
        return super().points()


@dataclass(frozen=True, eq=False)
class Reading:
    stamp: int
    epoch: int
    frame: Exposure
    hand: np.ndarray


@dataclass(frozen=True, eq=False)
class Packet:
    sequence: int
    reading: Reading
    scene: object
    failure: str | None
    body: dict
    meta: dict


class Preview:
    """One producer of camera frames and independent, non-blocking language events.

    A new exposure immediately invalidates all prior tickets, even if the worker
    is occupied. Only the most recent unprocessed exposure is retained. A new
    utterance reuses geometry but invalidates every previous language ticket.
    """

    def __init__(
        self, profile, *, interrupt=True, compute=prepare, max_age_ns=1_500_000_000
    ):
        if (
            not isinstance(profile, str)
            or not profile
            or type(max_age_ns) is not int
            or max_age_ns <= 0
        ):
            raise ValueError("Invalid profile or deadline")
        self.profile = profile
        self.max_age_ns = max_age_ns
        self.interrupt = interrupt
        self.compute = compute
        self.cv = Condition()
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.serial = self.sequence = 0
        self.latest = self.pending = self.ready = self.error = self.issued = (
            self.words
        ) = None
        self.busy = self.closed = False
        self.watermark = None
        self.history = deque(maxlen=128)

    def _check(self):
        if self.closed:
            raise RuntimeError("Closed preview")

    def _active(self, serial):
        with self.cv:
            return not self.closed and self.serial == serial

    def _invalidate(self):
        self.serial += 1
        self.ready = self.error = self.latest = self.issued = None
        if self.pending is not None:
            self.history.append((self.serial - 1, "skipped", monotonic_ns()))
            self.pending = None
        self.cv.notify_all()
        return self.serial

    def show(self, frame, hand, epoch, *, captured=None):
        stamp = monotonic_ns() if captured is None else captured
        with self.cv:
            self._check()
            token = self._invalidate()
            if (
                type(stamp) is not int
                or not 0 <= monotonic_ns() - stamp <= self.max_age_ns
            ):
                raise ValueError("Stale observation")
            if (
                type(epoch) is not int
                or epoch < 0
                or type(frame.step) is not int
                or frame.step < 0
            ):
                raise ValueError("Invalid motion or camera step")
            if self.watermark and (
                (epoch, frame.step) <= self.watermark[:2] or stamp < self.watermark[2]
            ):
                raise ValueError("Out-of-order observation")
            self.watermark = epoch, frame.step, stamp
        # Copy only once, outside the language lock. No later event can revive
        # the previous frame if this copy, the checks or the worker fail.
        f = (
            Interruptible(frame, lambda: self._active(token))
            if self.interrupt
            else Exposure(frame)
        )
        q = np.array(hand, dtype=float, copy=True)
        if q.shape != (8,) or not np.isfinite(q).all():
            raise ValueError("Missing robot state")
        q.setflags(write=False)
        with self.cv:
            if not self._active(token):
                return None
            self.latest = self.pending = Reading(stamp, epoch, f, q)
            if not self.busy:
                self.busy = True
                self.pool.submit(self._run)
            return token

    def _run(self):
        while True:
            with self.cv:
                if self.closed or self.pending is None:
                    self.busy = False
                    self.cv.notify_all()
                    return
                obs, token = self.pending, self.serial
                self.pending = None
                self.history.append((token, "start", monotonic_ns()))
            ready, failure = None, None
            try:
                ready = self.compute(
                    obs.frame, obs.hand, self.profile, None, obs.epoch, obs.stamp
                )
            except Exception as exc:
                failure = exc
            with self.cv:
                if self._active(token):
                    self.ready, self.error = ready, failure
                    event = "error" if failure else "ready"
                else:
                    event = (
                        "interrupted" if isinstance(failure, Replaced) else "discarded"
                    )
                self.history.append((token, event, monotonic_ns()))
                self.cv.notify_all()

    def say(self, words):
        """An empty or invalid utterance revokes old tickets before failing."""
        with self.cv:
            self._check()
            self.sequence += 1
            self.issued = self.words = None
            self.cv.notify_all()
            if not isinstance(words, str) or not words.strip():
                raise ValueError("No instruction")
            self.words = words
            return self.sequence

    def cancel(self):
        with self.cv:
            self._check()
            self.sequence += 1
            self.words = self.issued = None
            self.cv.notify_all()

    def take(self, sequence, *, timeout=3.0):
        """Return at most one packet for this wording and the latest exposure."""
        if timeout < 0:
            raise ValueError("Negative timeout")
        due = monotonic_ns() + int(timeout * 1e9)
        with self.cv:
            while True:
                self._check()
                if sequence != self.sequence or not self.words:
                    raise Replaced("Instruction changed")
                if self.issued is not None:
                    raise Replaced("Already issued")
                if self.error is not None:
                    raise self.error
                if self.ready is not None:
                    obs = self.latest
                    scene, failure, (body, meta) = self.ready.bind(
                        obs.frame,
                        obs.hand,
                        self.words,
                        self.profile,
                        None,
                        obs.epoch,
                        max_age_ns=self.max_age_ns,
                    )
                    self.issued = Packet(sequence, obs, scene, failure, body, meta)
                    return self.issued
                remaining = due - monotonic_ns()
                if remaining <= 0:
                    raise TimeoutError("No current preview")
                self.cv.wait(remaining / 1e9)

    def finish(self, packet):
        """One-shot acceptance of a returned inference, never authority to move."""
        with self.cv:
            if self.closed or self.issued is None or packet is not self.issued:
                return False
            self.issued = self.words = None
            age = monotonic_ns() - packet.reading.stamp
            return (
                packet.reading is self.latest
                and packet.sequence == self.sequence
                and 0 <= age <= self.max_age_ns
            )

    def close(self):
        with self.cv:
            self.closed = True
            self.words = None
            self._invalidate()
        self.pool.shutdown(wait=True)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
