"""Exchange an asynchronous language decision and a future physical observation."""

from observe import measure
from rua_relative.episode import consult, verify_reply, observe, image_hash, LIMIT, TAIL
from rua_relative.form import compact
from .survey import Survey
from rua_relative.rig import Apparatus
from rua_amend.tool import require_change
from .decision import request, bind
from .mail import Inbox
from .track import Watch

MODES = ("image", "serial", "overlap")
WAIT_FOR_MOTION = 32


class Listener:
    """Actor-side update. No environment labels or intervention schedule."""

    def __init__(self, arm, tick, words, alias, mode, queue):
        arm.interrupt(tick)
        self.epoch = arm.epoch
        self.arm = arm
        self.mode = mode
        self.mail = queue
        self.alias = alias
        self.words = words
        self.tick = tick
        self.decision = None
        self.first_seen = None
        self.measured = None
        self.applied = None
        self.code = ""
        ref = arm.move.origin
        self.watch = Watch(tick, arm.original[ref], arm.reference[ref])
        if mode == "overlap":
            self.mail.send(tick, *request(words, alias))

    def sample(self, tick, frame):
        arm = self.arm
        if arm.epoch != self.epoch or arm.state != "waiting":
            return
        arm.tick = tick
        signal = self.watch.feed(tick, frame)
        if signal and self.first_seen is None:
            self.first_seen = tick
            self.measured = signal.direction
            if self.mode != "overlap":
                self.mail.send(
                    tick,
                    *request(
                        self.words,
                        self.alias,
                        self.watch if self.mode == "image" else None,
                    ),
                )
        if self.first_seen is None and tick - self.tick >= WAIT_FOR_MOTION:
            arm.stop("No new, stable, unambiguous displacement")
            return
        reply = self.mail.ready(tick)
        if reply == "STOP":
            self.code = "X"
            arm.accept(tick, self.epoch, self.code)
            self.decision = tick
            return
        if self.first_seen is not None:
            if signal is None or self.measured != signal.direction:
                arm.stop("Inconsistent evidence while waiting for language")
                return
            if reply is not None:
                self.decision = tick
                try:
                    self.code = bind(
                        arm.program,
                        arm.progress,
                        arm.holding,
                        reply,
                        signal.direction,
                        images=self.mode == "image",
                    )
                    require_change(arm.program, arm.progress, self.code, arm.original)
                except ValueError as exc:
                    arm.stop(exc)
                    return
                arm.accept(tick, self.epoch, self.code)
                if not arm.done:
                    self.applied = tick

    def report(self):
        return dict(
            tick=self.tick,
            evidence=self.first_seen,
            direction=self.measured,
            decision=self.decision,
            applied=self.applied,
            code=self.code,
            frames=self.watch.log,
        )


def run(instance, mode, alias, ask, *, paced=False, record=None, history=None):
    if mode not in MODES:
        raise ValueError("No such policy")
    case = instance.scenario
    at = {}
    carrying = 0
    views = []
    encoders = []
    commands = []
    truth = []
    update = None
    if history is not None and paced:
        raise ValueError("Choose wall time or deterministic replay")
    queue = Inbox(ask, paced=paced) if history is None else history
    with Apparatus(case.layout) as world, queue as mail:
        frame = measure(0, 0, world.view())
        arm = Survey(frame, "live")
        body, meta = consult(frame, case.text, alias, "form", "", "", 0)
        first = verify_reply(ask(body), meta["request"])
        try:
            program = compact(first["text"], "form", arm.original)
        except ValueError:
            program = ""
        arm.accept(0, 0, program)
        for tick in range(LIMIT):
            mail.before(tick)
            if arm.progress == 1 and arm.phase == "carry" and update is None:
                carrying += 1
                if carrying == 3:
                    at["change"] = tick
                    update = Listener(arm, tick, case.edit, alias, mode, mail)
            if update is not None:
                age = tick - at["change"]
                if instance.condition == "slide" and age == instance.delay:
                    at["touch"] = tick
                    world.touch(case.first[0], case.force)
                if instance.condition == "stop" and age == 3:
                    at["button"] = tick
                    if not arm.done:
                        arm.interrupt(tick)
                        arm.accept(tick, arm.epoch, "X")
                if arm.state == "waiting":
                    shot = measure(tick, tick, world.view())
                    update.sample(tick, shot)
            current, image, wrist = observe(arm, world, tick, True)
            if current or wrist:
                views.append(
                    [
                        tick,
                        current.fingerprint if current else None,
                        image_hash(wrist) if wrist else None,
                    ]
                )
            q = world.read()
            command = arm.advance(tick, q, current, image, wrist)
            if tick == LIMIT - 1 and not arm.done:
                arm.stop("Control horizon exceeded")
            mail.issue()
            if record:
                record(world, arm, tick, at)
            encoders.append(q.tolist())
            commands.append(command.tolist())
            truth.append(world.truth().tolist())
            world.advance(command)
            if arm.done:
                break
        for _ in range(TAIL):
            encoders.append(world.read().tolist())
            truth.append(world.truth().tolist())
            world.advance(arm.command)
        public = dict(
            mode=mode,
            frame=frame.fingerprint,
            measurements={k: list(x.xy) for k, x in arm.original.items()},
            proposal=first,
            proposal_alias=alias,
            program=program,
            request=mail.finish(),
            result=update.report() if update else None,
            timing=mail.trace(),
            views=views,
            actual=encoders,
            commands=commands,
            events=arm.events,
            state=arm.state,
            reason=arm.reason,
        )
        return public, dict(at=at, poses=truth)
