"""Wall-clock speech interruption with a continuously stepping and rendering simulation."""

from collections import deque
import time

import numpy as np

from channel import Channel
from interlock import Output, hold
from listener import cancel
from observe import measure
from runtime import Controller
from synth import ACK
from world import HOME, World, Layout, HZ

NS = 1_000_000_000 // HZ
HORIZON = 500


class Agent:
    """Can only read camera, encoder, and admitted speech events."""

    def __init__(self, profile):
        self.profile = profile
        self.latest = deque(maxlen=12)
        self.agent = None
        self.pause = None
        self.stopped = None
        self.target = np.array(HOME)
        self.delivered = []

    @property
    def status(self):
        return self.stopped or (self.agent.terminal if self.agent else None)

    def step(self, shot, measured, previous, wrist, item):
        message = None
        start = False
        if item:
            kind, text, at = item
            self.delivered.append(
                dict(
                    tick=shot.tick,
                    kind=kind,
                    text=text,
                    published=at,
                    received=time.monotonic_ns(),
                )
            )
            if self.status:
                return self.target.copy(), "hold"
            if kind == "onset":
                self.pause = hold(measured, previous)
            elif kind == "final":
                self.pause = None
                if cancel(text):
                    self.stopped = "operator_stop" if text.strip() else "unclear"
                    self.target = hold(measured, previous)
                elif self.agent is None:
                    self.agent = Controller(text, self.profile)
                    self.agent.latest.extend(self.latest)
                    self.agent.target = self.target.copy()
                    start = True
                else:
                    message = text
            else:
                raise ValueError("Only an onset or a final transcript can be delivered")
        if self.status:
            return self.target.copy(), "hold"
        if self.pause is not None:
            self.target = self.pause.copy()
            if self.agent:
                # Keep observation current, without advancing the motion
                # or letting a pending answer authorize a command.
                self.agent.latest.append(shot)
                self.agent.target = self.target.copy()
            self.latest.append(shot)
            return self.target.copy(), "listening"
        self.latest.append(shot)
        if not self.agent:
            return self.target.copy(), "idle"
        self.target, phase = self.agent.tick_once(
            shot, measured, wrist, start=start, message=message
        )
        return self.target.copy(), phase

    def close(self):
        if not self.agent:
            return [], []
        self.agent.close()
        return self.agent.events, self.agent.requests


def play(case, profile, mode, decoder, synth):
    audio = [
        synth(case[k], case["voice"], case["speed"])
        for k in ("first", "follow")
        if case[k]
    ]
    response = synth(ACK)
    agent = Agent(profile)
    channel = Channel(decoder, mode == "barge")
    output = Output()
    rows, cue, end = [], None, None
    with World(Layout.parse(case["layout"])) as w:
        measure(w.clock, time.monotonic_ns(), w.view())
        w.view("wrist")
        channel.worker.start()
        begin = time.monotonic_ns()
        try:
            for i in range(HORIZON):
                due = begin + i * NS
                delay = (due - time.monotonic_ns()) / 1e9
                if delay > 0:
                    time.sleep(delay)
                if i == 12:
                    channel.enqueue(audio[0], "input")
                incoming = channel.receive()
                before = time.monotonic_ns()
                actual = w.read()
                truth = w.truth().tolist()
                shot = measure(w.clock, before, w.view())
                candidate, phase = agent.step(
                    shot, actual, output.previous, lambda: w.view("wrist"), incoming
                )
                command, blocked, issued = output.step(
                    channel, w, candidate, automated=True
                )
                if blocked:
                    agent.target = command.copy()
                    if agent.agent:
                        agent.agent.target = command.copy()
                if cue is None and phase == case["trigger"] and not blocked:
                    cue = i
                    channel.enqueue(response, "reply")
                    if len(audio) > 1:
                        channel.enqueue(audio[1], "input")
                rows.append(
                    dict(
                        tick=i,
                        due=due,
                        captured=before,
                        shot=shot.fingerprint,
                        actual=actual.tolist(),
                        poses=truth,
                        candidate=candidate.tolist(),
                        command=command.tolist(),
                        blocked=blocked,
                        issued=issued,
                        done=time.monotonic_ns(),
                        phase=phase,
                    )
                )
                finished = sum(e["kind"] == "final" for e in agent.delivered)
                if agent.status and (cue is None or finished >= len(audio)):
                    if end is None:
                        end = i
                    if i - end >= 6:
                        break
        finally:
            sound = channel.close()
            events, requests = agent.close()
    return dict(
        ticks=rows,
        audio=sound,
        events=events,
        delivered=agent.delivered,
        requests=requests,
        status=agent.status or "timeout",
        cue=cue,
    )
