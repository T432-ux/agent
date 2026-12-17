"""Public, frame-based relative placement with an interruptible servo.

This module has no access to task names, evaluation predicates, simulation
internals or the timing of future observations and instructions.
"""

from collections import deque
from math import dist
import numpy as np

from world import HOME
from control import Abort, limit
from observe import wrist_check
from .motion import Placement, Unclear, bounds, clear_cell, locate, landmark
from .plan import parse, project, revise


class Driver:
    def __init__(self, overview, mode):
        if mode not in ("project", "live"):
            raise ValueError("Unknown execution mode")
        self.mode = mode
        self.initial = overview
        self.original = {k: v for k, v in overview.regions.items() if v.kind == "piece"}
        self.poses = {k: v.xy for k, v in self.original.items()}
        self.reference = dict(self.poses)
        self.observations = deque(maxlen=3)
        self.completed = []
        self.program = ()
        self.state = "waiting"
        self.events = []
        self.command = np.array(HOME)
        self.tick = overview.tick
        self.start = overview.tick
        self.skill = None
        self.reason = None
        self.epoch = 0
        self.interrupted = None
        self.exposures = 0
        self.missing = 0
        self.retake = False
        self.ready_to_descend = deque(maxlen=3)

    @property
    def done(self):
        return self.state in ("paused", "stopped", "finished")

    @property
    def phase(self):
        return self.skill.phase if self.state == "moving" else self.state

    @property
    def progress(self):
        return len(self.completed)

    @property
    def holding(self):
        return bool(self.skill and self.skill.contact)

    @property
    def move(self):
        return self.program[self.progress]

    def log(self, key, **fields):
        self.events.append(
            dict(
                tick=self.tick,
                epoch=self.epoch,
                step=self.progress,
                event=key,
                **fields,
            )
        )

    def stop(self, why):
        self.reason = str(why)
        self.state = "stopped"
        self.log("stop", reason=self.reason, holding=self.holding)

    def interrupt(self, tick):
        if self.done:
            raise RuntimeError("Already terminal")
        self.tick = tick
        self.epoch += 1
        self.interrupted = self.state
        self.state = "waiting"
        self.log("hold", command=self.command.tolist(), holding=self.holding)

    def accept(self, tick, epoch, text):
        self.tick = tick
        if self.done or epoch != self.epoch or self.state != "waiting":
            self.log("discard", reply_epoch=epoch)
            return
        try:
            response = parse(text, self.original)
            revised = revise(self.program, self.progress, response, self.holding)
            self.log("plan", text=text, holding=self.holding)
            if not revised:
                self.state = "paused"
                self.log("pause", holding=self.holding)
                return
            predicted = project(revised, self.poses)
            for xy in predicted:
                bounds(xy)
            self.program = revised
            self.predicted = predicted
            self.observations.clear()
            self.ready_to_descend.clear()
            if self.interrupted == "moving":
                if not self.holding or self.skill.phase != "carry":
                    raise Unclear("Cannot replace an action during contact")
                self.redirect_pending = True
                self.state = "moving"
            else:
                self.state = "ready"
        except ValueError as exc:
            self.stop(exc)

    def where(self, shot):
        move = self.move
        if move.origin == move.piece:
            return self.pick_pose
        fresh = landmark(shot, self.original[move.origin], self.reference[move.origin])
        return fresh.xy

    def begin(self, shot, image, encoder):
        move = self.move
        source = locate(
            shot, self.original[move.piece], self.reference[move.piece], 0.08
        )
        self.pick_pose = source.xy
        reference = self.where(shot)
        goal = (
            move.target(reference)
            if self.mode == "live"
            else self.predicted[self.progress]
        )
        bounds(goal)
        fraction = clear_cell(image, goal)
        self.skill = Placement(shot, source, goal, encoder)
        self.map = image
        self.anchor = reference
        self.remeasured = None
        self.observations.clear()
        self.redirect_pending = False
        self.wait = 0
        self.ready_to_descend.clear()
        self.retake = False
        self.wrist_ok = False
        self.state = "moving"
        self.log(
            "begin",
            action=move.key(),
            shot=shot.fingerprint,
            reference=reference,
            source=source.xy,
            target=goal,
            clear=fraction,
        )

    def update(self, shot, actual):
        move = self.move
        if move.piece == move.origin:
            if self.redirect_pending:
                goal = (
                    self.predicted[self.progress]
                    if self.mode == "project"
                    else move.target(self.pick_pose)
                )
                self.change(goal, actual, None)
            return True
        if shot is not None:
            try:
                p = self.where(shot)
            except Unclear:
                self.observations.clear()
                self.log("obscured")
            else:
                self.observations.append((self.tick, p))
                self.log("seen", xy=p, shot=shot.fingerprint)
        ok = (
            len(self.observations) >= 2
            and self.tick - self.observations[-1][0] <= 2
            and 0 < self.observations[-1][0] - self.observations[-2][0] <= 3
            and dist(self.observations[-1][1], self.observations[-2][1]) <= 0.003
        )
        if ok:
            self.remeasured = self.observations[-1][1]
            goal = (
                move.target(self.remeasured)
                if self.mode == "live"
                else self.predicted[self.progress]
            )
            if self.redirect_pending or dist(goal, self.skill.target) > 0.004:
                self.change(goal, actual, self.remeasured)
        return ok

    def change(self, goal, actual, reference):
        before = self.skill.target
        fraction = clear_cell(self.map, goal)
        self.skill.redirect(goal, actual)
        self.redirect_pending = False
        self.log(
            "redirect", before=before, target=goal, reference=reference, clear=fraction
        )

    def verify(self, shot):
        s = self.skill
        part = locate(shot, self.original[self.move.piece], s.target, 0.012)
        relative = self.move.target(self.where(shot))
        if dist(relative, part.xy) > 0.010:
            raise Unclear("Observed release does not satisfy the latest relation")
        self.log("released", xy=part.xy, requested=relative, shot=shot.fingerprint)
        self.reference[self.move.piece] = part.xy
        self.completed.append(self.move)
        self.skill = None
        if self.retake:
            self.state = "restore"
            self.start = self.tick
        else:
            self.conclude()

    def conclude(self):
        if len(self.completed) == len(self.program):
            self.state = "finished"
            self.log("finish")
        else:
            self.state = "between"
            self.start = self.tick

    def need_image(self, tick):
        if self.missing and self.state == "moving":
            return True
        if self.state in ("ready", "verify"):
            return True
        if self.state == "between":
            return tick - self.start >= 10
        return self.phase in ("carry", "lower") and (
            self.skill.elapsed == 0 or self.redirect_pending or tick % 2 == 0
        )

    def advance(self, tick, actual, shot=None, image=None, wrist=None):
        self.tick = tick
        if shot is not None:
            if shot.tick != tick:
                raise ValueError("Stale scene")
            self.exposures += 1
        try:
            if self.state == "moving":
                if self.holding and self.phase != "release" and actual[6] < 0.014:
                    raise Unclear("Lost contact while observing")
                if self.need_image(tick) and shot is None:
                    self.observations.clear()
                    self.ready_to_descend.clear()
                    self.missing += 1
                    self.log("no_view", count=self.missing, holding=self.holding)
                    if self.missing >= 8:
                        raise Unclear("Overhead signal unavailable")
                    return self.command.copy()
                if self.missing:
                    self.log("restored", count=self.missing)
                    self.missing = 0
            if self.state in ("restore", "look"):
                if tick - self.start > 32:
                    raise Unclear("Unsettled during a clear-view move")
                goal = np.array(HOME)
                if self.state == "look":
                    goal[0] = self.clear_x
                self.command = limit(self.command, goal)
                if np.max(np.abs(actual - goal)) < 0.0035 and np.allclose(
                    self.command, goal
                ):
                    if self.state == "look":
                        self.state = "verify"
                    else:
                        self.conclude()
                return self.command.copy()
            if self.state == "between" and tick - self.start >= 10:
                self.state = "ready"
            if self.state == "ready":
                if shot is None:
                    raise Unclear("No fresh image for transfer")
                self.begin(shot, image, actual)
            if self.state == "verify":
                if shot is None:
                    raise Unclear("Cannot confirm release")
                try:
                    self.verify(shot)
                except Unclear as exc:
                    if self.retake or self.holding or actual[2] < 0.14:
                        raise
                    self.clear_x = 0.17 if self.skill.target[0] < 0 else -0.17
                    self.retake = True
                    self.log("extra_view", reason=str(exc), position=self.clear_x)
                    self.state = "look"
                    self.start = tick
            if self.state == "moving":
                s = self.skill
                before = s.phase
                if before == "descend" and not self.wrist_ok:
                    if wrist is None:
                        raise Unclear("Missing wrist view")
                    evidence = wrist_check(s.shot.regions[s.pick], wrist)
                    self.log("wrist", **evidence)
                    if not evidence["confirmed"]:
                        raise Unclear("Missing source at wrist")
                    self.wrist_ok = True
                if before == "carry" or before == "lower" and s.elapsed == 0:
                    ready = self.update(shot, actual)
                    if before == "lower" and self.move.piece != self.move.origin:
                        if not ready or s.phase != "lower":
                            self.ready_to_descend.clear()
                        else:
                            self.ready_to_descend.append(self.remeasured)
                        ready = (
                            len(self.ready_to_descend) == 3
                            and max(
                                dist(p, self.remeasured) for p in self.ready_to_descend
                            )
                            < 0.0018
                        )
                    if before == "carry":
                        self.ready_to_descend.clear()
                    if not ready and (before == "lower" or self.redirect_pending):
                        self.wait += 1
                        if self.wait > 14:
                            raise Unclear("No current stable reference")
                        return self.command.copy()
                self.command = limit(self.command, s.advance(actual))
                if before != s.phase:
                    self.log("phase", old=before, new=s.phase)
                if s.finished:
                    self.state = "verify"
        except (ValueError, Abort) as exc:
            self.stop(exc)
        return self.command.copy()
