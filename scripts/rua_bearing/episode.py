"""Timed sensor and actuator boundary, shared by the two parameterizations."""

from observe import measure
from rua_echo.sound import Audio
from rua_compass.mail import Inbox
from rua_compass.groups import Replay
from rua_latch.commit import Latch
from rua_relative.episode import consult, verify_reply, observe, image_hash, LIMIT, TAIL
from rua_relative.form import compact
from rua_relative.rig import Apparatus
from .control2d import Robot, Correction
from .scenes import MODES


def issue(mail, feed, arm, prior, proposal, late, tick, history):
    # The controller's waiting state persists once it reads the onset. The
    # send check bridges the earlier tick in which a late message is unread.
    action = proposal.tolist()
    if history is not None:
        stamps = history["timing"]
        messages = history["audio"]["delivery"]
        pending = bool(stamps) and any(
            m["kind"] == "onset"
            and m["tick"] > tick
            and m["at"] <= stamps["commands"][tick]
            for m in messages
        )
        outgoing = Latch("commit").select(False, pending, prior, action)
    elif feed.channel:
        sent, pending, outgoing = Latch("commit").issue(
            feed.channel, False, prior, action
        )
        mail.command.append(sent)
    else:
        pending = False
        outgoing = action
    if pending:
        arm.command[:] = outgoing
        late.append(dict(tick=tick, prior=prior, proposal=action))
    return outgoing


def run(scene, mode, alias, ask, samples, decoder, *, paced=False, history=None):
    if mode not in MODES or history and paced:
        raise ValueError("Unknown mode or mixed clocks")
    at = {}
    first = scene.case
    contacts = []
    poses = []
    state = []
    frames = []
    commands = []
    late = []
    change = None
    queue = (
        Inbox(ask, paced=paced)
        if not history or not history["timing"]
        else Replay(ask, history)
    )
    feed = Audio(decoder, samples, paced=paced, playback=history and history["audio"])
    with Apparatus(first.layout) as world, queue as mail:
        initial = measure(0, 0, world.view())
        arm = Robot(initial, "live")
        body, meta = consult(initial, first.text, alias, "form", "", "", 0)
        proposal = verify_reply(ask(body), meta["request"])
        try:
            program = compact(proposal["text"], "form", arm.original)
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
                            contacts.append(t)
                            world.touch(first.first[0], force)
                prior = arm.command.tolist()
                for message in feed.receive(t):
                    if change is None:
                        if (
                            message["kind"] != "onset"
                            or not arm.holding
                            or arm.phase != "carry"
                        ):
                            arm.stop("No in-flight placement to revise")
                            break
                        change = Correction(arm, mode, alias, mail, t)
                        at["change"] = t
                    change.message(t, message["kind"], message["text"])
                if change and arm.state == "waiting":
                    change.observe(t, measure(t, t, world.view()))
                f, r, w = observe(arm, world, t, True)
                if f or w:
                    frames.append(
                        [t, f.fingerprint if f else None, image_hash(w) if w else None]
                    )
                q = world.read()
                u = arm.advance(t, q, f, r, w)
                if t == LIMIT - 1 and not arm.done:
                    arm.stop("Control horizon exceeded")
                out = issue(mail, feed, arm, prior, u, late, t, history)
                commands.append(out)
                state.append(q.tolist())
                poses.append(world.truth().tolist())
                world.advance(out)
                if arm.done:
                    break
        for _ in range(TAIL):
            state.append(world.read().tolist())
            poses.append(world.truth().tolist())
            world.advance(arm.command)
        return dict(
            mode=mode,
            alias=alias,
            frame=initial.fingerprint,
            measurements={k: list(v.xy) for k, v in arm.original.items()},
            proposal=proposal,
            program=program,
            audio=feed.evidence(),
            request=mail.finish(),
            timing=mail.trace(),
            update=change.dump() if change else None,
            late=late,
            views=frames,
            actual=state,
            commands=commands,
            events=arm.events,
            state=arm.state,
            reason=arm.reason,
        ), dict(poses=poses, at=at, contact=contacts)
