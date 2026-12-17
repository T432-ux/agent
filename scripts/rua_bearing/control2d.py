"""Use a current reference and the direction of an observed slide, in metres."""

from dataclasses import dataclass
from math import dist, hypot, isfinite
import re
from statistics import median

from rua_compass.survey import Survey
from rua_echo.episode import Update
from rua_echo.evidence import History, prompt
from rua_relative.motion import landmark, Unclear, bounds
from rua_relative.plan import revise
from .scenes import MODES


def unit(delta):
    if (
        len(delta) != 2
        or not all(map(isfinite, delta))
        or not 0.017 <= hypot(*delta) <= 0.078
    ):
        raise ValueError("Missing or ambiguous displacement")
    return tuple(float(v / hypot(*delta)) for v in delta)


def project(delta, mode):
    if mode not in MODES:
        raise ValueError("Unknown measurement")
    xy = unit(delta)
    if mode == "vector":
        return xy
    dim = int(abs(xy[1]) > abs(xy[0]))
    return tuple(
        (1.0 if v > 0 else -1.0) if i == dim else 0.0 for i, v in enumerate(xy)
    )


@dataclass(frozen=True)
class Directed:
    piece: str
    origin: str
    cm: int
    heading: tuple

    def target(self, position):
        if not (
            len(position) == 2
            and len(self.heading) == 2
            and all(map(isfinite, position))
            and 8 <= self.cm <= 30
            and abs(hypot(*self.heading) - 1) < 1e-8
        ):
            raise ValueError("Invalid placement geometry")
        return tuple(
            x + delta * self.cm / 100
            for x, delta in zip(position, self.heading, strict=True)
        )

    def key(self):
        return f"{self.piece}{self.origin}@{self.cm}"


class Trail(History):
    """Record a slide only after both endpoints have been measured repeatedly."""

    def add(self, frame):
        if self.observations and self.observations[-1]["tick"] + 1 != frame.tick:
            raise ValueError("Nonconsecutive observation")
        rec = dict(tick=frame.tick, image=frame.fingerprint, xy=None)
        self.observations.append(rec)
        try:
            current = landmark(frame, self.part, self.near)
        except Unclear:
            self.samples.clear()
            return None
        rec["xy"] = list(current.xy)
        self.samples.append(current.xy)
        if (
            len(self.samples) < 3
            or max(dist(a, b) for a in self.samples for b in self.samples) > 0.003
        ):
            return None
        point = tuple(median(v) for v in zip(*self.samples))
        if self.base is None:
            if dist(point, self.near) > 0.008:
                return None
            self.base = point
        movement = tuple(b - a for a, b in zip(self.base, point, strict=True))
        if hypot(*movement) >= 0.017:
            try:
                heading = unit(movement)
            except ValueError:
                return None
            self.slides.append(
                dict(tick=frame.tick, delta=list(movement), heading=list(heading))
            )
            self.base = point
        return point


def select(arm, words, events, mode):
    req = re.fullmatch(r"(first|last) ([89]|[12][0-9]|30)", words)
    if not req or not events:
        raise ValueError("No grounded event for the instruction")
    turn, cm = req[1], int(req[2])
    obs = events[0 if turn == "first" else -1]
    current = arm.move
    if current.piece == current.origin or arm.progress != len(arm.program) - 1:
        raise ValueError("Ambiguous pending step")
    return Directed(current.piece, current.origin, cm, project(obs["delta"], mode))


class Robot(Survey):
    def steer(self, tick, epoch, move, point):
        if (
            epoch != self.epoch
            or self.state != "waiting"
            or self.interrupted != "moving"
            or not self.holding
            or self.skill.phase != "carry"
            or self.mode != "live"
            or move.origin != self.move.origin
            or move.piece != self.move.piece
        ):
            raise Unclear("Cannot authorize a new target")
        self.tick = tick
        target = move.target(point)
        bounds(target)
        program = self.program[: self.progress] + (move,)
        self.program = revise(self.program, self.progress, program, self.holding)
        self.predicted = self.predicted[: self.progress] + (target,)
        self.log(
            "bearing",
            ref=move.origin,
            source=move.piece,
            cm=move.cm,
            heading=list(move.heading),
        )
        self.observations.clear()
        self.ready_to_descend.clear()
        # Driver.update still needs new views and must check the landing patch.
        self.redirect_pending = True
        self.state = "moving"


class Correction(Update):
    def __init__(self, *args):
        super().__init__(*args)
        self.history = Trail(self.history.part, self.history.near)

    def observe(self, tick, shot):
        arm = self.arm
        if arm.done or arm.state != "waiting" or self.epoch != arm.epoch:
            return
        arm.tick = tick
        position = self.history.add(shot)
        if self.sent is None:
            if (
                self.final is not None
                and tick - self.final >= 4
                and position is not None
            ):
                if not all(self.words):
                    arm.stop("No usable transcription")
                    return
                body, key, self.indices = prompt(
                    "track", self.history, " ".join(self.words), self.alias
                )
                self.mail.send(tick, body, key)
                self.sent = tick
                self.locked = position
            elif tick - self.tick >= 180:
                arm.stop("No complete instruction and stationary landmark")
                return
        if self.sent is None:
            return
        if position is None or dist(position, self.locked) > 0.004:
            arm.stop("Fresh landmark no longer agrees with the request")
            return
        reply = self.mail.ready(tick)
        if reply is None:
            return
        self.response = tick
        if reply == "STOP":
            self.code = "X"
            arm.accept(tick, self.epoch, "X")
            return
        try:
            move = select(arm, reply, self.history.slides, self.mode)
            arm.steer(tick, self.epoch, move, position)
        except ValueError as exc:
            arm.stop(exc)
            return
        self.code = move.key()
        self.applied = tick
