"""Isolated digital input and response streams, driven by a wall or a sample clock."""

from collections import deque
from time import monotonic_ns

import numpy as np
from listener import BLOCK, Listener
from channel import Channel, digest
from synth import ACK


def clips(scene, render):
    return {
        "reply": render(ACK, 4, 1.0),
        "input": render(scene.case.edit, scene.voice, scene.speed),
    }


def metadata(data):
    return {
        k: {"sha256": digest(x), "packets": len(x) // BLOCK} for k, x in data.items()
    }


class Audio:
    def __init__(self, decoder, data, *, paced=False, playback=None):
        self.data = data
        self.paced = paced
        self.playback = playback
        self.schedule = {}
        self.delivery = []
        self.index = 0
        self.events = []
        self.buffer = deque()
        self.reply = deque()
        self.track = []
        self.zeros = np.zeros(BLOCK, dtype="<i2")
        self.channel = None
        if playback is None:
            if paced:
                self.channel = Channel(decoder, True)
            else:
                self.listener = Listener(decoder)

    def __enter__(self):
        if self.channel:
            self.channel.worker.start()
        return self

    def __exit__(self, *args):
        if self.channel:
            self.record = self.channel.close()

    def play(self, tick, name):
        if name in self.schedule:
            raise ValueError("Audio replayed twice")
        self.schedule[name] = tick
        if self.playback is not None:
            return
        if self.channel:
            self.channel.enqueue(self.data[name], name)
        else:
            queue = self.buffer if name == "input" else self.reply
            queue.extend(self.data[name].reshape(-1, BLOCK))

    def publish(self, kind, text):
        dropped = 0
        if kind in ("onset", "final"):
            dropped = len(self.reply)
            self.reply.clear()
        self.events.append(
            dict(index=self.index, kind=kind, text=text, dropped=dropped)
        )

    def receive(self, tick):
        if self.playback is not None:
            events = [p for p in self.playback["delivery"] if p["tick"] == tick]
        elif self.channel:
            events = []
            while True:
                msg = self.channel.receive()
                if not msg:
                    break
                kind, text, stamp = msg
                events.append(
                    dict(
                        tick=tick,
                        kind=kind,
                        text=text,
                        at=stamp,
                        received=monotonic_ns(),
                    )
                )
        else:
            events = []
            offset = len(self.events)
            # Exactly 50 packets per 20 servo ticks, including silent intervals.
            while self.index < (tick + 1) * 5 // 2:
                x = self.buffer.popleft() if self.buffer else self.zeros
                y = self.reply.popleft() if self.reply else None
                self.listener.feed(x.astype(np.float32) / 32768, self.publish)
                self.track.append([digest(x), None if y is None else digest(y)])
                self.index += 1
            for e in self.events[offset:]:
                if e["kind"] in ("onset", "final"):
                    events.append(
                        dict(
                            tick=tick, kind=e["kind"], text=e["text"], packet=e["index"]
                        )
                    )
        self.delivery.extend(events)
        return events

    def evidence(self):
        if self.playback is not None:
            info = self.playback["record"]
        elif self.channel:
            info = self.record
        else:
            info = dict(blocks=self.track, events=self.events)
        return dict(
            schedule=self.schedule,
            delivery=self.delivery,
            record=info,
            clips=metadata(self.data),
        )


def validate(info, clips, paced, decoder=None):
    """Reconstruct both PCM streams, and optionally repeat every ASR update."""
    if info["clips"] != metadata(clips):
        raise ValueError("Different voice input")
    r = info["record"]
    steps = info["schedule"]
    blocks = r["blocks"]
    events = r["events"]
    if paced:
        when = {}
        for ins in r["injections"]:
            key = ins["kind"]
            if (
                key in when
                or ins["digest"] != digest(clips[key])
                or ins["blocks"] != len(clips[key]) // BLOCK
            ):
                raise ValueError("Mismatched digital source")
            when[key] = next(
                (i for i, row in enumerate(blocks) if row["read"] >= ins["at"]),
                len(blocks),
            )
        if set(when) != set(steps):
            raise ValueError("Different injection schedule")
        sequence = [(x["input"], x["output"]) for x in blocks]
    else:
        when = {k: t * 5 // 2 for k, t in steps.items()}
        sequence = blocks
    listener = Listener(decoder) if decoder is not None else None
    cut = min(
        (e["index"] for e in events if e["kind"] in ("onset", "final")),
        default=len(blocks),
    )
    log = []
    zero = np.zeros(BLOCK, dtype="<i2")
    pcm = {k: x.reshape(-1, BLOCK) for k, x in clips.items()}
    overlap = 0
    for i, (x, y) in enumerate(sequence):
        left = i - when.get("input", len(blocks))
        right = i - when.get("reply", len(blocks))
        word = pcm["input"][left] if 0 <= left < len(pcm["input"]) else zero
        out = (
            pcm["reply"][right] if 0 <= right < len(pcm["reply"]) and i <= cut else None
        )
        if digest(word) != x or (None if out is None else digest(out)) != y:
            raise ValueError(f"Wrong packet at {i}")
        if out is not None and 0 <= left < len(pcm["input"]):
            overlap += 1
        if listener is not None:
            listener.feed(
                word.astype(np.float32) / 32768, lambda k, t: log.append((i, k, t))
            )
    if listener is not None and log != [
        (e["index"], e["kind"], e["text"]) for e in events
    ]:
        raise ValueError("Recognition mismatch")
    admitted = [e for e in events if e["kind"] in ("onset", "final")]
    if (not paced and len(info["delivery"]) != len(admitted)) or len(
        info["delivery"]
    ) > len(admitted):
        raise ValueError("Undetected speech")
    for e, m in zip(admitted, info["delivery"]):
        if (e["kind"], e["text"]) != (m["kind"], m["text"]):
            raise ValueError("Changed words")
        if paced:
            if e["at"] != m["at"] or e["at"] > m["received"]:
                raise ValueError("Causality violation")
        elif not (
            m["packet"] == e["index"]
            and m["tick"] * 5 // 2 <= e["index"] < (m["tick"] + 1) * 5 // 2
        ):
            raise ValueError("Incorrect delivery tick")
    return overlap
