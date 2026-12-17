"""Physically replay the common pickup, then run a real 20 Hz command channel."""

from contextlib import contextmanager
from math import dist
from threading import Thread
from time import monotonic_ns, sleep

import numpy as np

from observe import measure
from rua_compass.mail import PERIOD_NS
from rua_compass.survey import Survey
from rua_echo.sound import Audio, validate
from rua_relative.episode import consult, verify_reply, observe, image_hash
from rua_relative.form import compact
from rua_relative.protocol import digest
from rua_relative.rig import Apparatus
from .commit import Latch


def resume(world, item, prior):
    p = prior["public"]
    c = item.case
    tick = p["audio"]["schedule"]["reply"]
    initial = measure(0, 0, world.view())
    _, meta = consult(initial, c.text, p["alias"], "form", "", "", 0)
    reply = verify_reply(p["proposal"], meta["request"])
    arm = Survey(initial, "live")
    program = compact(reply["text"], "form", arm.original)
    if initial.fingerprint != p["frame"] or program != p["program"]:
        raise ValueError("Different public scene")
    arm.accept(0, 0, program)
    seen = []
    for t in range(tick):
        f, im, wrist = observe(arm, world, t, True)
        if f or wrist:
            seen.append(
                [t, f.fingerprint if f else None, image_hash(wrist) if wrist else None]
            )
        q = world.read()
        candidate = arm.advance(t, q, f, im, wrist)
        if not (
            np.array_equal(candidate, p["commands"][t])
            and np.array_equal(q, p["actual"][t])
            and np.array_equal(world.truth(), prior["private"]["poses"][t])
        ):
            raise ValueError(f"Different pre-interruption trajectory at {t}")
        world.advance(candidate)
    if not (
        arm.progress == 1
        and arm.holding
        and arm.phase == "carry"
        and seen == [ref for ref in p["views"] if ref[0] < tick]
    ):
        raise ValueError("Different arm pose or observation prefix")
    return arm, tick


def wait_until(target):
    dt = target - monotonic_ns()
    if dt > 0:
        sleep(dt / 1e9)


@contextmanager
def voice(decoder, samples, offset, replay):
    audio = Audio(decoder, samples, paced=True, playback=replay and replay["audio"])
    with audio as feed:
        if replay:
            feed.schedule = replay["audio"]["schedule"].copy()
            yield feed
        else:
            feed.play(0, "reply")
            due = monotonic_ns() + 4 * PERIOD_NS + offset * 1_000_000
            errors = []

            def input_stream():
                try:
                    wait_until(due)
                    feed.play(4, "input")
                except Exception as exc:
                    errors.append(exc)

            sender = Thread(target=input_stream)
            sender.start()
            try:
                yield feed
            finally:
                sender.join()
                if errors:
                    raise errors[0]


def run(item, old, mode, offset, samples, decoder=None, replay=None):
    gate = Latch(mode)
    trace = []
    with Apparatus(item.case.layout) as world:
        arm, origin = resume(world, item, old)
        prefix = digest(
            [
                arm.events,
                arm.command.tolist(),
                world.read().tolist(),
                world.truth().tolist(),
            ]
        )
        first = None
        with voice(decoder, samples, offset, replay) as feed:
            for i in range(65):
                if replay:
                    saved = replay["trace"][i]
                    start = saved["start"]
                else:
                    if trace:
                        wait_until(trace[-1]["start"] + PERIOD_NS)
                    start = monotonic_ns()
                t = origin + i
                messages = feed.receive(i)
                accepted = any(m["kind"] == "onset" for m in messages)
                if accepted and first is None:
                    first = i
                    arm.interrupt(t)
                prev = arm.command.tolist()
                f, im, wrist = observe(arm, world, t, True)
                q = world.read()
                candidate = arm.advance(t, q, f, im, wrist).tolist()
                if replay:
                    issued, pending = saved["issued"], saved["pending"]
                    actual = gate.select(accepted, pending, prev, candidate)
                else:
                    issued, pending, actual = gate.issue(
                        feed.channel, accepted, prev, candidate
                    )
                # Protect the stored setpoint as well as the command in flight.
                arm.command = np.asarray(actual, dtype=float)
                trace.append(
                    dict(
                        tick=i,
                        start=start,
                        issued=issued,
                        pending=pending,
                        polled=accepted,
                        source=gate.first,
                        prior=prev,
                        proposal=candidate,
                        action=actual,
                        feedback=q.tolist(),
                        poses=world.truth().tolist(),
                        image=f.fingerprint if f else None,
                        wrist=image_hash(wrist) if wrist else None,
                    )
                )
                world.advance(arm.command)
        return dict(
            mode=mode,
            offset=offset,
            start=origin,
            prefix=prefix,
            trace=trace,
            audio=feed.evidence(),
            events=arm.events,
        )


def score(item, result, samples, decoder=None):
    a = result["audio"]
    validate(a, samples, True, decoder)
    events = [e for e in a["record"]["events"] if e["kind"] == "onset"]
    stamps = [e["at"] for e in events]
    sent = a["delivery"]
    receipts = {m["at"]: m["tick"] for m in sent if m["kind"] == "onset"}
    if len(receipts) != len(events):
        raise ValueError("Missing speech between publish and poll")
    rows = result["trace"]
    if len(rows) != 65:
        raise ValueError("Incomplete control window")
    gate = Latch(result["mode"])
    for i, t in enumerate(rows):
        begin, end = t["start"], t["issued"]
        polled = i in receipts.values()
        pending = any(time <= end and receipts[time] > i for time in stamps)
        if (
            t["tick"] != i
            or begin > end
            or i
            and rows[i - 1]["issued"] >= begin
            or any(not begin <= m["received"] <= end for m in sent if m["tick"] == i)
            or i
            and rows[i - 1]["action"] != t["prior"]
            or polled != t["polled"]
            or pending != t["pending"]
            or gate.select(polled, pending, t["prior"], t["proposal"]) != t["action"]
            or gate.first != t["source"]
        ):
            raise ValueError("Inconsistent decision or timestamps")
    stats = dict(
        detected=bool(events),
        slow=sum(t["issued"] - t["start"] > PERIOD_NS for t in rows),
        cycles=len(rows),
        intervened=any(t["source"] == "late" for t in rows),
        held=any(t["source"] for t in rows),
    )
    if not events:
        return stats
    onset = stamps[0]
    seq = [t for t in rows if t["issued"] > onset]
    old = [t for t in seq if t["action"] != t["prior"]]
    latched = next(t for t in seq if t["source"])
    first = seq[0]
    after = seq[:21]
    if len(after) != 21:
        raise ValueError("Insufficient post-interruption readings")
    key = item.case.second[0]
    obj0 = after[0]["poses"][key]
    start = after[0]["feedback"]
    residual = max(dist(start[:3], t["feedback"][:3]) for t in after)
    moved = max(dist(obj0[:3], t["poses"][key][:3]) for t in after)
    secure = all(
        0.014 < t["feedback"][6] < 0.037
        and t["poses"][key][2] > 0.08
        and dist(t["feedback"][:2], t["poses"][key][:2]) < 0.024
        for t in after
    )
    if any(t["action"] != latched["action"] for t in seq if t["source"]):
        raise ValueError("A command escaped the hold")
    start_audio = next(
        x["at"] for x in a["record"]["injections"] if x["kind"] == "input"
    )
    return dict(
        **stats,
        old=len(old),
        first=first["tick"],
        hold=latched["tick"],
        retained=secure,
        pending_change=first["pending"] and first["proposal"] != first["prior"],
        onset_ms=round((onset - start_audio) / 1e6, 3),
        hold_ms=round((latched["issued"] - onset) / 1e6, 3),
        first_send_ms=round((first["issued"] - onset) / 1e6, 3),
        object_mm=round(1000 * moved, 4),
        hand_mm=round(1000 * residual, 4),
    )
