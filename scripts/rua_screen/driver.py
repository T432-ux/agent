"""Single-flight screen decisions and physical button handling. No simulator state access."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import time

import numpy as np

from control import limit
from pad import buttons, press, render, pose
from receipt import parse, reject, hold_count, axis_record, field_record
from reader import MODES, HELD, STRUCTURED, infer, keymap, reference, transcript
from world import HOME

TURN_LIMIT = 12
MAX_AGE = 1_800_000_000


class Pilot:
    def __init__(self, seed, profile, mode, *, model=infer, display=None):
        if mode not in MODES:
            raise ValueError("Unknown raster input")
        self.seed = seed
        self.profile = profile
        self.mode = mode
        self.model = model
        self.display = display
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.messages = []
        self.history = []
        self.initial = None
        self.command = np.array(HOME)
        self.goal = self.command.copy()
        self.phase = "idle"
        self.last = ""
        self.feedback = ""
        self.job = None
        self.epoch = 0
        self.requests = []
        self.events = []
        self.stable = 0
        self.previous = None
        self.terminal = None

    def event(self, kind, **kwargs):
        self.events.append(
            dict(
                kind=kind,
                epoch=self.epoch,
                tick=self.now,
                at=time.monotonic_ns(),
                **kwargs,
            )
        )

    def terminate(self, why):
        self.phase = self.terminal = why
        self.event("finish", reason=why)

    def interrupt(self, message, when):
        self.messages.append(message)
        self.history.clear()
        self.initial = None
        self.feedback = ""
        self.epoch += 1
        self.goal = self.command.copy()
        self.stable = 0
        self.phase = "ready"
        self.event("language", received=when, message=message)

    def invoke(self, shot, wrist, actual):
        image = render(shot, wrist(), actual, self.goal, self.seed, self.last)
        ordinal = len(self.requests)
        if self.display:
            self.display(ordinal, image)
        self.event(
            "submit",
            index=ordinal,
            frame=sha256(image).hexdigest(),
            captured=shot.captured,
        )
        self.pending = self.events[-1]
        self.shown = pose(actual)
        legend = keymap(self.seed) if self.mode == "legend" else ""
        if self.mode == "anchor":
            if self.initial is None:
                self.initial = reference(image, shot)
            legend = transcript(self.initial, actual, self.goal, self.seed)
        self.job = self.pool.submit(
            self.model,
            image,
            tuple(self.messages),
            self.profile,
            legend,
            self.mode,
            self.feedback,
            tuple(self.history),
        )

    def accept(self):
        job, self.job = self.job, None
        q = job.result()
        i = len(self.requests)
        self.requests.append(q)
        if self.terminal or self.epoch != self.pending["epoch"]:
            self.event("stale", index=i)
        elif time.monotonic_ns() - self.pending["captured"] > MAX_AGE:
            self.event("expired", index=i)
        else:
            key = (
                q["text"][0]
                if self.mode == "axis"
                else q["text"][-1]
                if self.mode in HELD
                else q["text"][-2]
            )
            b = next(b for b in buttons(self.seed) if b.key == key)
            if self.mode in ("field", "anchor"):
                item = field_record(q["text"], self.shown)
            elif self.mode == "axis":
                item = axis_record(q["text"], self.shown, b.action)
            elif self.mode in STRUCTURED:
                item = parse(q["text"] + ("1" if self.mode in HELD else ""))
            else:
                item = None
            key, n = item["key"] if item else q["text"]
            self.feedback = ""
            if self.mode in HELD:
                n = str(hold_count(item, self.shown, b.action))
                item["key"] = key + n
            if self.mode in ("checked", *HELD):
                reason = reject(item, self.shown, b.action)
                if reason:
                    self.feedback = q["text"] + "\n" + reason
                    self.event("veto", index=i, reason=reason)
                    return
            x, y = b.center
            hit, self.goal = press(self.goal, self.seed, x, y, int(n))
            if hit != b:
                raise ValueError("No matching visual control")
            self.event(
                "press",
                index=i,
                pixel=[x, y],
                action=b.action,
                requested=int(n),
                goal=self.goal.tolist(),
            )
            if b.action in ("done", "stop"):
                self.terminate(b.action)
            else:
                count = n if b.action[-1] in "+-" else "1"
                self.last = f"{b.action.upper()}   x{count}"
                if self.mode in ("field", "anchor"):
                    self.history.append(self.last + " | " + q["text"])
                elif self.mode == "axis":
                    self.history.append(self.last + " | AIM " + q["text"].split()[-1])
                elif self.mode == "memory":
                    aim = q["text"].splitlines()[1]
                    self.history.append(f"{self.last} | {aim}")
                self.phase = "moving"
                self.stable = 0

    def step(self, shot, wrist, actual, message=None, hard_stop=False):
        self.now = shot.tick
        if hard_stop and not self.terminal:
            self.goal = self.command.copy()
            self.terminate("manual_stop")
        if message and not self.terminal:
            self.interrupt(*message)
        if self.job and self.job.done():
            self.accept()
        if self.phase == "moving":
            reached = np.allclose(self.command, self.goal, atol=1e-7)
            accurate = (
                np.max(np.abs(actual[:3] - self.goal[:3])) < 0.002
                and np.max(np.abs(actual[3:6] - self.goal[3:6])) < 0.022
            )
            quiet = (
                self.previous is not None
                and np.max(np.abs(actual - self.previous)) < 0.001
            )
            self.stable = self.stable + 1 if reached and accurate and quiet else 0
            if self.stable >= 3:
                self.phase = "ready"
                self.event("settled")
            elif (self.now - self.pending["tick"]) > 75:
                self.goal = self.command.copy()
                self.terminate("tracking_stopped")
        if self.phase == "ready" and not self.job:
            if len(self.requests) >= TURN_LIMIT:
                self.terminate("budget")
            else:
                self.invoke(shot, wrist, actual)
        self.previous = actual.copy()
        self.command = limit(self.command, self.goal)
        return self.command.copy()

    def close(self):
        self.pool.shutdown(wait=True, cancel_futures=False)
        if self.job:
            if not self.terminal:
                self.terminate("timeout")
            self.accept()
