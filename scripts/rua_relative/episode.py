"""Run two identical public policies under private, event-driven disturbances."""

from hashlib import sha256
from time import monotonic_ns

from observe import measure
from rua_runs import line
from .driver import Driver
from .form import request, compact
from .rig import Apparatus

# The fast physical comparison uses a fixed wait in both conditions. Model
# latency is recorded separately. A paced run may supply its own schedule.
WAIT = 5
LIMIT = 510
TAIL = 10


def image_hash(image):
    h = sha256()
    for channel in image:
        h.update(channel.tobytes())
    return h.hexdigest()


def consult(initial, message, alias, style, update, previous, placed):
    payload, rgb = request(
        initial,
        message,
        alias,
        style=style,
        update=update,
        previous=previous,
        done=placed,
    )
    identifier = sha256(line(payload)[:-1]).hexdigest()
    return payload, dict(image=rgb, request=identifier, update=update, placed=placed)


def consume(driver, result, style, tick, epoch):
    try:
        action = compact(result["text"], style, driver.original)
    except ValueError:
        action = ""
    driver.accept(tick, epoch, action)


class Interventions:
    """The simulator can *read* controller phase, but never selects its moves."""

    def __init__(self, case):
        self.case = case
        self.at = {}
        self.carry_ticks = 0

    def deliver(self, tick, arm, world):
        if arm.progress != 1:
            return ""
        if "touch" not in self.at and arm.phase == self.case.force_at():
            self.at["touch"] = tick
            world.touch(self.case.first[0], self.case.force)
        if arm.phase == "carry":
            self.carry_ticks += 1
            if self.carry_ticks >= 3:
                if self.case.edit and "change" not in self.at:
                    self.at["change"] = tick
                    return self.case.edit
                if self.case.kind == "hidden" and arm.need_image(tick):
                    self.at.setdefault("dropout", tick)
        return ""


def observe(arm, world, tick, connected):
    rgb = world.view() if arm.need_image(tick) and connected else None
    frame = measure(tick, tick, rgb) if rgb else None
    wrist = world.view("wrist") if arm.phase == "descend" and not arm.wrist_ok else None
    return frame, rgb, wrist


def verify_reply(reply, identifier):
    if not (
        reply["request_sha256"] == identifier
        and isinstance(reply["text"], str)
        and reply["sent"] <= reply["first"] <= reply["end"]
        and min(reply["input_tokens"], reply["output_tokens"]) > 0
    ):
        raise ValueError("Invalid or unmatched inference")
    return reply


def run(case, mode, style, alias, ask, *, clock=None, record=None):
    """The private scorer gets the separate body trajectory once execution ends.

    ask takes *only* the serialized model input. With no clock it returns the
    response immediately in virtual time. A paced schedule runs that same call
    in a worker while we keep stepping the simulation.
    """
    turns = []
    commands = []
    actual = []
    poses = []
    views = []
    trigger = Interventions(case)
    with Apparatus(case.layout) as world:
        initial = measure(0, 0, world.view())
        arm = Driver(initial, mode)
        payload, turn = consult(initial, case.text, alias, style, "", "", 0)
        reply = verify_reply(ask(payload), turn["request"])
        turns.append(dict(turn, tick=0, epoch=0, accepted=0, reply=reply))
        consume(arm, reply, style, 0, 0)
        if clock:
            clock.start()
        pending = None
        for tick in range(LIMIT):
            if clock:
                clock.begin(tick)
            update = trigger.deliver(tick, arm, world)
            if update:
                arm.interrupt(tick)
                previous = turns[-1]["reply"]["text"]
                body, data = consult(
                    initial, case.text, alias, style, update, previous, arm.progress
                )
                turns.append(dict(data, tick=tick, epoch=arm.epoch))
                if clock:
                    clock.submit(ask, body)
                else:
                    pending = ask(body)
            if "accepted" not in turns[-1]:
                last = turns[-1]
                if clock:
                    pending = clock.ready()
                if pending is not None and (clock or tick - last["tick"] >= WAIT):
                    last["reply"] = verify_reply(pending, last["request"])
                    last["accepted"] = tick
                    consume(arm, pending, style, tick, last["epoch"])
                    pending = None
            frame, rgb, wrist = observe(arm, world, tick, "dropout" not in trigger.at)
            if frame or wrist:
                views.append(
                    [
                        tick,
                        frame.fingerprint if frame else None,
                        image_hash(wrist) if wrist else None,
                    ]
                )
            encoders = world.read()
            command = arm.advance(tick, encoders, frame, rgb, wrist)
            if tick == LIMIT - 1 and not arm.done:
                arm.stop("Control horizon exceeded")
            if record:
                record(world, arm, tick, trigger.at)
            poses.append(world.truth().tolist())
            actual.append(encoders.tolist())
            commands.append(command.tolist())
            if clock:
                clock.issue(tick, monotonic_ns())
            world.advance(command)
            if arm.done:
                break
        for _ in range(TAIL):
            poses.append(world.truth().tolist())
            actual.append(world.read().tolist())
            world.advance(arm.command)
        if "accepted" not in turns[-1]:
            raise RuntimeError("Unfinished model request")
        public = dict(
            mode=mode,
            style=style,
            alias=alias,
            frame=initial.fingerprint,
            measurements={k: list(v.xy) for k, v in arm.original.items()},
            turns=turns,
            commands=commands,
            actual=actual,
            views=views,
            events=arm.events,
            state=arm.state,
            reason=arm.reason,
        )
        if clock:
            public["timing"] = clock.report()
        return public, dict(at=trigger.at, poses=poses)
