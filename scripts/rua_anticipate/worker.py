"""Prepare one optional decision while listening. Only a matching final can use it.

Public inputs are the stream of completed ASR packet levels and hypotheses, the
normal camera and measured gripper state. Only the original controller can act.
"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from time import monotonic_ns
from unittest.mock import patch

import interaction
import runtime
from decide import Input
from listener import cancel, LEVEL
from rua_listen.domain import with_buttons
from rua_anticipate import prefix

UPDATE = "Instruction updated. Previous request cancelled."
GRIP = (
    " The gripper is holding the piece at transit height. "
    "There is no need to pick again. Choose a tray or stop."
)


def prepare(controller, previous, current, measured, words):
    if not previous or cancel(words):
        return None
    if controller is None:
        return Input(0, (words,), previous, current)
    if controller.job is not None or controller.terminal or not controller.active:
        return None
    skill = controller.active
    held = skill.phase in ("carry", "lower")
    if held:
        if not (skill.contact and measured[2] >= 0.14 and measured[6] >= 0.014):
            return None
    elif skill.phase not in ("approach", "descend"):
        return None
    return Input(
        controller.epoch + 1,
        (*controller.speech, words),
        previous,
        current,
        UPDATE + (GRIP if held else ""),
        holding=held,
    )


class Session:
    """One inference queue, including discarded work. One owner of all side effects."""

    def __init__(self, profile, enabled, infer):
        if LEVEL != prefix.LEVEL:
            raise ValueError("Changed ASR energy threshold")
        self.enabled, self.profile, self.infer = enabled, profile, infer
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.calls = []
        self.monitor = prefix.Reader()
        self.offset = 0
        self.pending = None
        self.attempted = set()
        self.bus = self.client = None
        self.admission = None
        self.turn = -1

    def observe(self):
        # Do not inspect inputs, injection history, outgoing audio or oracle events.
        with self.bus.lock:
            n = len(self.bus.samples)
            levels = [b["level"] for b in self.bus.samples[self.monitor.index + 1 : n]]
            updates = []
            for e in self.bus.events[self.offset :]:
                if e["index"] >= n:
                    break
                updates.append((e["index"], e["kind"], e["text"]))
            self.offset += len(updates)
        for level in levels:
            i = self.monitor.index + 1
            self.monitor.update(i, level, [(k, w) for j, k, w in updates if j == i])

    def issue(self, q, draft=None):
        if len(self.calls) >= runtime.MAX_REQUESTS:
            raise RuntimeError("Inference budget exceeded")
        info = dict(
            id=len(self.calls),
            words=list(q.instruction),
            feedback=q.feedback,
            queued=monotonic_ns(),
            turn=self.turn,
            source=q.current.tick,
            draft=asdict(draft) if draft else None,
            accepted=None,
        )
        job = self.pool.submit(self.infer, q, self.profile, "delta", "brief")
        self.calls.append((info, job))
        return info, job

    def draft(self, shot, measured):
        x = self.monitor.candidate()
        if (
            not self.enabled
            or x is None
            or x.onset in self.attempted
            or len(self.calls) + 1 >= runtime.MAX_REQUESTS
            or self.client.pause is None
            or self.client.status
        ):
            return
        recent = self.client.latest
        q = prepare(
            self.client.agent, recent[0] if recent else None, shot, measured, x.words
        )
        if q:
            self.attempted.add(x.onset)
            info, job = self.issue(q, x)
            self.pending = (x, q, info, job)

    def match(self, controller):
        if not self.pending or not self.admission:
            return None
        x, q, info, job = self.pending
        _, final, published = self.admission
        if (
            info["turn"] == self.turn
            and info["queued"] < published
            and self.monitor.confirms(x, final)
            and q.instruction == tuple(controller.speech)
            and q.epoch == controller.epoch
            and q.holding == (controller.held is not None)
            and q.feedback == controller.feedback
            and monotonic_ns() - q.current.captured <= runtime.MAX_AGE_MS * 1_000_000
        ):
            return q, info, job
        return None

    def submit(self, controller):
        if controller.job is not None:
            raise RuntimeError("Inference mailbox occupied")
        use = self.match(controller)
        if use is None:
            if len(self.calls) >= runtime.MAX_REQUESTS:
                controller.finish("budget", controller.target)
                return
            q = Input(
                controller.epoch,
                tuple(controller.speech),
                controller.latest[0],
                controller.latest[-1],
                controller.feedback,
                holding=controller.held is not None,
            )
            info, job = self.issue(q)
        else:
            q, info, job = use
        if info["accepted"] is not None:
            raise RuntimeError("Repeated authorization")
        info["accepted"] = monotonic_ns()
        controller.query, controller.job = q, job
        controller.log("submit", number=info["id"], query_tick=q.current.tick)
        controller.submitted = len(self.calls)
        controller.waiting = False

    def factories(self):
        session = self

        class Controller(runtime.Controller):
            def send(self):
                session.submit(self)

        class Clocked(interaction.Channel):
            def __init__(self, *args):
                super().__init__(*args)
                session.bus = self

        class Agent(interaction.Agent):
            def __init__(self, profile):
                super().__init__(profile)
                session.client = self

            def step(self, shot, measured, previous, wrist, item):
                if item and item[0] == "onset":
                    session.turn += 1
                    session.pending = None
                session.observe()
                final = item is not None and item[0] == "final"
                session.admission = item if final else None
                try:
                    if item is None:
                        session.draft(shot, measured)
                    return super().step(shot, measured, previous, wrist, item)
                finally:
                    session.admission = None
                    if final:
                        session.pending = None

        return dict(Controller=Controller, Channel=Clocked, Agent=Agent)

    def close(self):
        self.pool.shutdown(wait=True)
        return [meta | dict(response=job.result()) for meta, job in self.calls]


def play(case, profile, enabled, decoder, synth, *, infer=with_buttons):
    """The simulation harness alone sees the scenario. Run one episode per process at a time."""
    session = Session(profile, enabled, infer)
    try:
        with patch.multiple(interaction, **session.factories()):
            r = interaction.play(case, profile, "barge", decoder, synth)
    finally:
        calls = session.close()
    return r | dict(calls=calls)
