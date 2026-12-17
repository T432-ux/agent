"""Stream control of a pair of independent grasps with an editable remaining instruction."""

from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import math
import re
from time import monotonic_ns

import numpy as np

from control import Abort, limit
from interlock import hold
from observe import wrist_check
from runtime import moved
from program import current_ref, infer, parse
from tracking import Placement
from world import HOME

MODES = ("last", "bound", "live")
MAX_NS = 1_800_000_000


class Executor:
    """No task/environment handle, object identity or target state crosses this boundary."""

    def __init__(
        self, profile, mode, decide=infer, *, mailbox=None, clock=monotonic_ns
    ):
        if mode not in MODES:
            raise ValueError(mode)
        self.mode, self.profile = mode, profile
        self.decide = decide
        self.history = deque(maxlen=15)
        self.pool = (
            mailbox if mailbox is not None else ThreadPoolExecutor(max_workers=1)
        )
        self.clock = clock
        self.active = self.pending = self.terminal = None
        self.epoch = self.index = 0
        self.retreat = False
        self.words = []
        self.first = self.remaining = None
        self.target = np.array(HOME)
        self.calls = []
        self.events = []

    def log(self, event, **fields):
        self.events.append(
            dict(
                event=event,
                stage=self.index,
                tick=self.history[-1].tick,
                epoch=self.epoch,
                at=self.clock(),
                **fields,
            )
        )

    def stop(self, status, actual, reason=None):
        self.target = hold(actual, self.target)
        self.terminal = status
        self.log("end", status=status, reason=reason)
        return self.target.copy(), "hold"

    def send(self, view):
        if self.pending or len(self.calls) >= 2:
            raise Abort("Language budget exhausted")
        prior = self.history[0] if not self.index and self.mode != "last" else None
        ref = current_ref(view, self.first) if self.index else None
        self.log("submit", reference=ref)
        self.pending = (
            self.epoch,
            view,
            self.pool.submit(
                self.decide, view, prior, tuple(self.words), self.profile, ref
            ),
        )

    def dispatch(self, view, source, term):
        key = current_ref(view, source)
        if math.dist(source.xy, view.regions[key].xy) > 0.008:
            raise Abort("Source moved before dispatch")
        relative = current_ref(view, self.first) if self.index else None
        self.active = Placement(
            view, key, replace(term, source=key), self.target, relative
        )
        self.log("dispatch", binding=self.active.binding)

    def ready(self, view, actual):
        version, original, reply = self.pending
        result = reply.result()
        self.calls.append(result)
        self.pending = None
        self.log("ready", source_tick=original.tick)
        if version != self.epoch or self.events[-1]["at"] - original.captured > MAX_NS:
            return self.stop("stale", actual)
        commands = parse(result["text"], result["keys"], self.index == 1)
        if not commands:
            return self.stop("abstained", actual)
        if not self.index:
            later = commands[1]
            self.remaining = (original.regions[later.source], later)
        current = commands[0]
        self.dispatch(view, original.regions[current.source], current)
        return None

    def execute(self, view, actual, wrist):
        skill = self.active
        if skill.finished:
            check = skill.check(view)
            self.log("observed", **check)
            if not check["visible"]:
                return self.stop("unconfirmed", actual)
            if self.index:
                return self.stop("verified", actual)
            self.first = view.match(skill.initial)
            self.index = 1
            self.dispatch(view, *self.remaining)
            skill = self.active
        if skill.phase == "approach" and moved(skill.initial, view):
            raise Abort("Target changed during approach")
        if skill.phase == "descend" and not skill.elapsed:
            check = wrist_check(skill.initial, wrist())
            self.log("wrist", **check)
            if not check["confirmed"]:
                raise Abort("Source absent from wrist")
        if self.mode == "live":
            result = skill.track(view, actual)
            if result is not None:
                self.log("track", **result)
                if result["waiting"]:
                    return self.target.copy(), "wait_reference"
        phase = skill.phase
        self.target = skill.advance(actual)
        return self.target.copy(), phase

    def tick(self, view, actual, wrist, message=None):
        self.history.append(view)
        if self.terminal:
            return self.target.copy(), "hold"
        try:
            if message:
                self.epoch += 1
                self.words.append(message)
                self.log("language", text=message)
                if re.search(r"\b(stop|cancel)\b|停下|取消", message, re.I):
                    return self.stop("operator_stop", actual)
                if self.epoch == 1:
                    self.send(view)
                else:
                    if (
                        self.index != 1
                        or not self.active
                        or self.active.phase != "approach"
                    ):
                        return self.stop("interrupted_contact", actual)
                    self.active = None
                    self.retreat = True
                    self.target = hold(actual, self.target)
                    self.log("interrupt")
                    return self.target.copy(), "hold"
            if self.retreat:
                self.target = limit(self.target, np.array(HOME))
                if np.max(np.abs(actual - HOME)) < 0.004:
                    self.retreat = False
                    self.send(view)
                return self.target.copy(), "rescan"
            if self.pending and self.pending[2].done():
                end = self.ready(view, actual)
                if end is not None:
                    return end
            if self.active:
                return self.execute(view, actual, wrist)
        except (Abort, ValueError) as exc:
            return self.stop("refused", actual, str(exc))
        return self.target.copy(), "hold"

    def close(self):
        self.pool.shutdown(wait=True)
        if self.pending:
            self.calls.append(self.pending[2].result())
        return self.calls, self.events
