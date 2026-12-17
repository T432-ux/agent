"""Capture the ongoing camera stream while listening, even during model latency."""

from math import dist

from observe import measure
from rua_compass.mail import Inbox
from rua_compass.groups import Replay
from rua_compass.survey import Survey
from rua_relative.episode import consult, verify_reply, observe, image_hash, LIMIT, TAIL
from rua_relative.form import compact
from rua_relative.rig import Apparatus
from .sound import Audio
from .evidence import History, prompt, apply, KINDS


class Update:
    """The controller sees events from the microphone emulator and current frames."""

    def __init__(self, arm, mode, alias, mail, tick):
        arm.interrupt(tick)
        self.epoch = arm.epoch
        self.tick = tick
        self.arm = arm
        self.mode = mode
        self.alias = alias
        self.mail = mail
        ref = arm.move.origin
        self.history = History(arm.original[ref], arm.reference[ref])
        self.words = []
        self.final = None
        self.sent = None
        self.locked = None
        self.indices = None
        self.applied = None
        self.code = ""
        self.response = None

    def message(self, tick, kind, words):
        self.arm.tick = tick
        if kind == "onset":
            if self.sent is not None or self.arm.state != "waiting":
                self.arm.stop("Additional speech interrupted an earlier decision")
            self.final = None
        elif kind == "final":
            self.words.append(words.strip())
            self.final = tick
        else:
            raise ValueError("Unexpected ASR message")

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
                try:
                    question, sha, self.indices = prompt(
                        self.mode, self.history, " ".join(self.words), self.alias
                    )
                except ValueError as exc:
                    arm.stop(exc)
                    return
                self.mail.send(tick, question, sha)
                self.sent = tick
                self.locked = position
            elif tick - self.tick >= 180:
                arm.stop("No complete instruction and stationary landmark")
                return
        if self.sent is not None:
            if position is None or dist(position, self.locked) > 0.004:
                arm.stop("Fresh landmark no longer agrees with the request")
                return
            reply = self.mail.ready(tick)
            if reply is not None:
                self.response = tick
                try:
                    self.code = apply(arm, self.mode, reply, self.history.slides)
                except ValueError as exc:
                    arm.stop(exc)
                    return
                arm.accept(tick, self.epoch, self.code)
                if not arm.done:
                    self.applied = tick

    def dump(self):
        h = self.history
        return dict(
            tick=self.tick,
            words=self.words,
            final=self.final,
            sent=self.sent,
            indices=self.indices,
            applied=self.applied,
            code=self.code,
            read=self.response,
            samples=h.observations,
            slides=h.slides,
        )


def run(
    scene, mode, alias, ask, clips, decoder, *, paced=False, history=None, record=None
):
    if mode not in KINDS:
        raise ValueError("Unknown experiment")
    case = scene.case
    at = {}
    contact = []
    encoders = []
    poses = []
    commands = []
    views = []
    update = None
    queue = Inbox(ask, paced=paced) if history is None else Replay(ask, history)
    feed = Audio(
        decoder,
        clips,
        paced=paced,
        playback=None if history is None else history["audio"],
    )
    with Apparatus(case.layout) as world, queue as mail:
        initial = measure(0, 0, world.view())
        arm = Survey(initial, "live")
        body, meta = consult(initial, case.text, alias, "form", "", "", 0)
        first = verify_reply(ask(body), meta["request"])
        try:
            program = compact(first["text"], "form", arm.original)
        except ValueError:
            program = ""
        arm.accept(0, 0, program)
        with feed:
            for t in range(LIMIT):
                mail.before(t)
                if (
                    arm.progress == 1
                    and arm.phase == "carry"
                    and "reply" not in feed.schedule
                ):
                    feed.play(t, "reply")
                if "reply" in feed.schedule and t == feed.schedule["reply"] + 4:
                    feed.play(t, "input")
                if "input" in feed.schedule:
                    for delay, force in scene.motion:
                        if t == feed.schedule["input"] + delay:
                            at.setdefault("touch", t)
                            contact.append(t)
                            world.touch(case.first[0], force)
                for msg in feed.receive(t):
                    if update is None:
                        if (
                            msg["kind"] != "onset"
                            or not arm.holding
                            or arm.phase != "carry"
                        ):
                            arm.stop("No held placement available to change")
                            break
                        update = Update(arm, mode, alias, mail, t)
                        at["change"] = t
                    update.message(t, msg["kind"], msg["text"])
                if update and arm.state == "waiting":
                    update.observe(t, measure(t, t, world.view()))
                frame, image, wrist = observe(arm, world, t, True)
                if frame or wrist:
                    views.append(
                        [
                            t,
                            frame.fingerprint if frame else None,
                            image_hash(wrist) if wrist else None,
                        ]
                    )
                q = world.read()
                action = arm.advance(t, q, frame, image, wrist)
                if t == LIMIT - 1 and not arm.done:
                    arm.stop("Control horizon exceeded")
                mail.issue()
                if record:
                    record(world, arm, t, at, update)
                commands.append(action.tolist())
                encoders.append(q.tolist())
                poses.append(world.truth().tolist())
                world.advance(action)
                if arm.done:
                    break
        for _ in range(TAIL):
            encoders.append(world.read().tolist())
            poses.append(world.truth().tolist())
            world.advance(arm.command)
        public = dict(
            mode=mode,
            alias=alias,
            frame=initial.fingerprint,
            measurements={k: list(v.xy) for k, v in arm.original.items()},
            proposal=first,
            program=program,
            audio=feed.evidence(),
            request=mail.finish(),
            timing=mail.trace(),
            update=update.dump() if update else None,
            views=views,
            actual=encoders,
            commands=commands,
            events=arm.events,
            state=arm.state,
            reason=arm.reason,
        )
        return public, dict(poses=poses, at=at, contact=contact)
