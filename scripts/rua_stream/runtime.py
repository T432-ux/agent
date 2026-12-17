"""Asynchronous observation, language updates and versioned dispatch for a simulator.

Only the capture thread owns MuJoCo. One local inference can be in flight. A
superseding observation replaces pending input, never queues a video backlog.
"""

from collections import deque
from concurrent.futures import ThreadPoolExecutor
import math
import time

import numpy as np

from control import Abort, Skill, limit
from decide import Input, decide
from observe import reached, wrist_check
from world import HOME, LO, HI

MAX_AGE_MS = 1800
MAX_REQUESTS = 5


def moved(source, shot):
    """Require positive evidence. A shrinking, self-occluded patch is not motion."""
    current = shot.match(source)
    return (
        current is not None
        and current.width * current.length > 0.64 * source.width * source.length
        and math.dist(source.xy, current.xy) > 0.03
    )


class Controller:
    def __init__(
        self,
        instruction,
        profile,
        *,
        memory="delta",
        syntax="brief",
        delivery="live",
        paused=False,
        infer=decide,
    ):
        if delivery not in ("live", "turn"):
            raise ValueError(delivery)
        self.profile, self.memory, self.syntax = profile, memory, syntax
        self.delivery, self.paused = delivery, paused
        self.infer = infer
        self.speech = [instruction]
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.job = None
        self.epoch = 0
        self.latest = deque(maxlen=13)
        self.events = []
        self.requests = []
        self.active = None
        self.held = None
        self.target = np.array(HOME)
        self.terminal = None
        self.retreat = False
        self.waiting = False
        self.action_epoch = None
        self.first_dispatch = None
        self.submitted = 0
        self.feedback = ""
        self.blocked_ns = 0
        self.input_changed = False

    def close(self):
        self.pool.shutdown(wait=True, cancel_futures=True)

    def log(self, kind, **kw):
        self.events.append(
            dict(
                tick=self.tick,
                at=time.monotonic_ns(),
                epoch=self.epoch,
                kind=kind,
                **kw,
            )
        )

    def finish(self, status, actual, **kw):
        self.terminal = status
        self.target = np.clip(actual, LO, HI)
        skill = self.active or self.held
        if skill and skill.contact:
            self.target[-1] = skill.goal[-1]
        self.active = None
        self.log("finish", status=status, **kw)

    def replace(self, actual, feedback, *, retreat=False):
        if self.active and self.active.phase not in ("approach", "descend"):
            if (
                self.active.contact
                and actual[2] >= 0.14
                and actual[6] >= 0.014
                and self.active.phase in ("carry", "lower")
            ):
                self.held = self.active
            else:
                self.finish("interrupted_contact", actual)
                return
        if self.held:
            feedback += (
                " The gripper is holding the piece at transit height. "
                "There is no need to pick again. Choose a tray or stop."
            )
        self.epoch += 1
        self.feedback = feedback
        self.log("interrupt", message=feedback)
        self.target = np.clip(actual, LO, HI)
        if self.held:
            self.target[-1] = self.held.goal[-1]
        self.active = None
        self.action_epoch = None
        self.retreat = retreat
        self.waiting = True
        self.input_changed = False

    def send(self):
        if self.job is not None:
            raise RuntimeError("Inference mailbox occupied")
        if self.submitted >= MAX_REQUESTS:
            self.finish("budget", self.target)
            return
        prior = self.latest[0] if len(self.latest) > 1 else None
        self.query = Input(
            self.epoch,
            tuple(self.speech),
            prior,
            self.latest[-1],
            self.feedback,
            holding=self.held is not None,
        )
        self.log("submit", number=self.submitted, query_tick=self.query.current.tick)
        self.job = self.pool.submit(
            self.infer, self.query, self.profile, self.memory, self.syntax
        )
        self.submitted += 1
        self.waiting = False
        if self.paused:
            start = time.monotonic_ns()
            try:
                self.job.result(timeout=22)
            finally:
                self.blocked_ns += time.monotonic_ns() - start

    def accept(self, shot, actual):
        result = self.job.result()
        self.job = None
        self.requests.append(result)
        current = self.query.current
        pair = result["pair"]
        if (
            result["epoch"] != self.query.epoch
            or result["captured"] != current.captured
            or result["holding"] != self.query.holding
        ):
            raise RuntimeError("Mismatched inference response")
        if result["epoch"] != self.epoch:
            self.log("stale", reason="language", pair=pair)
            self.waiting = True
            return
        if (time.monotonic_ns() - current.captured) / 1e6 > MAX_AGE_MS:
            self.log("stale", reason="deadline", pair=pair)
            self.replace(actual, "Observation expired. Inspect the current view.")
            return
        if pair is None:
            self.log("veto", reason="Malformed pair", pair=pair)
            self.replace(
                actual,
                "Choose a tray key, or X to stop."
                if self.held
                else "Choose both keys, or XX to abstain. Never mix X and a selected letter.",
            )
            return
        if pair == "XX":
            self.finish("held_stopped" if self.held else "abstained", actual)
            return
        pick, place = pair
        try:
            if self.held:
                if pick != "H" or place not in current.regions:
                    raise ValueError("Select a visible tray key")
                skill = self.held
                skill.redirect(current.regions[place], actual)
            else:
                skill = Skill(current, pick, place, actual)
        except ValueError as error:
            self.log("veto", reason=str(error), pair=pair)
            self.replace(
                actual, str(error) + ". Recheck the letters in the current view."
            )
            return
        for ref in place if self.held else pair:
            old = current.regions[ref]
            new = shot.match(old)
            if (
                new is None
                or math.dist(old.xy, new.xy) > 0.008
                or abs(old.z - new.z) > 0.006
                or abs(old.width - new.width) > 0.012
            ):
                self.log("stale", reason="geometry", pair=pair)
                self.replace(
                    actual, "The view changed. Pick again from the current image."
                )
                return
        resuming = self.held is not None
        self.active = skill
        self.held = None
        self.action_epoch = self.epoch
        if self.first_dispatch is None:
            self.first_dispatch = self.tick
        self.log(
            "resume" if resuming else "dispatch",
            pair=pair,
            request=len(self.requests) - 1,
            query_tick=current.tick,
            age_ms=(time.monotonic_ns() - current.captured) / 1e6,
        )

    def tick_once(self, shot, actual, wrist, *, start=False, message=None, stop=False):
        """Process public inputs before accepting a model reply, including on the same tick."""
        self.tick = shot.tick
        self.latest.append(shot)
        if self.terminal:
            return self.target.copy(), "hold"
        if stop:
            self.finish("operator_stop", actual)
            return self.target.copy(), "hold"
        if start:
            self.waiting = True
        if message:
            self.speech.append(message)
            self.input_changed = True
            self.log("language", message=message)
        active = self.active
        checkpoint = (
            active and active.phase in ("descend", "lower") and active.elapsed == 0
        )
        observe = self.delivery == "live" or not active or checkpoint
        if self.input_changed and observe:
            self.replace(actual, "Instruction updated. Previous request cancelled.")
        elif active and observe and active.phase == "approach":
            if moved(active.shot.regions[active.pick], shot):
                self.replace(
                    actual,
                    "The selected surface moved. Use its current measured position.",
                )
        if self.terminal:
            return self.target.copy(), "hold"
        if self.retreat:
            self.target = limit(self.target, np.array(HOME))
            if np.max(np.abs(actual - HOME)) < 0.005:
                self.retreat = False
            return self.target.copy(), "rescan"
        if self.job and self.job.done():
            self.accept(shot, actual)
        if self.waiting and not self.job and not self.terminal:
            self.send()
            if self.paused:
                self.accept(shot, actual)
        if self.active is None:
            return self.target.copy(), "hold"
        if self.active.finished:
            ok = reached(self.active.shot, shot, self.active.pick, self.active.place)
            self.finish("verified" if ok else "unconfirmed", actual)
            return self.target.copy(), "hold"
        phase = self.active.phase
        if phase == "descend" and self.active.elapsed == 0:
            observed = wrist_check(self.active.shot.regions[self.active.pick], wrist())
            self.log("wrist", **observed)
            if not observed["confirmed"]:
                self.replace(
                    actual,
                    "Wrist depth did not confirm the selected surface. Reobserve.",
                    retreat=True,
                )
                return self.target.copy(), "hold"
        if self.action_epoch != self.epoch:
            raise RuntimeError("A superseded command reached the servo")
        try:
            self.target = self.active.advance(actual)
        except Abort as exc:
            self.finish("tracking_stopped", actual, reason=str(exc))
            phase = "hold"
        return self.target.copy(), phase
