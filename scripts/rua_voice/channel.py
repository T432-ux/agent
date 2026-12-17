"""Paced digital input and response channels. No access to audio hardware."""

from collections import deque
from hashlib import sha256
from threading import Event, Lock, Thread
from time import monotonic_ns

import numpy as np

from listener import Listener, BLOCK, RATE

PERIOD = BLOCK * 1_000_000_000 // RATE


def digest(pcm):
    return sha256(pcm.astype("<i2", copy=False).tobytes()).hexdigest()


class Channel:
    """PCM source, decoder, response stream and an inbox shared with the servo.

    Only a causal detection or a final transcript can enter the control
    inbox. The listener sees the continuous samples, without packet markers,
    reference text, expected intent, scheduled interruption or robot state.
    """

    def __init__(self, model, barge):
        self.listener = Listener(model)
        self.barge = barge
        self.lock = Lock()
        self.closed = Event()
        self.inbox = deque()
        self.inputs = deque()
        self.reply = deque()
        self.samples = []
        self.events = []
        self.injections = []
        self.error = None
        self.zero = np.zeros(BLOCK, dtype="<i2")
        self.worker = Thread(target=self.consume)

    def enqueue(self, pcm, kind):
        if pcm.ndim != 1 or pcm.dtype != np.dtype("<i2") or len(pcm) % BLOCK:
            raise ValueError("Requires whole PCM16 blocks")
        frames = pcm.reshape(-1, BLOCK)
        with self.lock:
            dest = self.inputs if kind == "input" else self.reply
            if dest or kind not in ("input", "reply"):
                raise ValueError("Unexpected or overlapping audio segment")
            dest.extend(frames)
            self.injections.append(
                dict(
                    at=monotonic_ns(), kind=kind, blocks=len(frames), digest=digest(pcm)
                )
            )

    def consume(self):
        try:
            t0 = monotonic_ns()
            index = 0
            while True:
                due = t0 + (index + 1) * PERIOD
                if self.closed.wait(max(0, (due - monotonic_ns()) / 1e9)):
                    return
                with self.lock:
                    started = monotonic_ns()
                    chunk = self.inputs.popleft() if self.inputs else self.zero
                    speaker = self.reply.popleft() if self.reply else None
                level = self.listener.feed(
                    chunk.astype(np.float32) / 32768, self.publish
                )
                self.samples.append(
                    dict(
                        due=due,
                        read=started,
                        done=monotonic_ns(),
                        input=digest(chunk),
                        output=digest(speaker) if speaker is not None else None,
                        level=level,
                    )
                )
                index += 1
        except BaseException as exc:
            self.error = exc
            self.closed.set()

    def publish(self, kind, text):
        with self.lock:
            at = monotonic_ns()
            admitted = kind == "final" or (self.barge and kind == "onset")
            dropped = 0
            if admitted:
                dropped = len(self.reply)
                self.reply.clear()
                self.inbox.append((kind, text, at))
            self.events.append(
                dict(
                    index=len(self.samples),
                    at=at,
                    kind=kind,
                    text=text,
                    admitted=admitted,
                    dropped=dropped,
                )
            )

    def receive(self):
        with self.lock:
            if self.error:
                raise self.error
            return self.inbox.popleft() if self.inbox else None

    def close(self):
        self.closed.set()
        self.worker.join()
        if self.error:
            raise self.error
        return dict(blocks=self.samples, events=self.events, injections=self.injections)
