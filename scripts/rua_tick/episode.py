"""Independently clocked physics, camera acquisition and speech in MuJoCo."""

from threading import Thread
from time import monotonic_ns

import mujoco as mj
import numpy as np

from observe import measure
from world import World
from rua_compass.mail import PERIOD_NS
from rua_latch.episode import voice, resume, wait_until
from rua_relative.protocol import digest
from rua_relative.rig import Apparatus
from .servo import Servo

STEP_NS = 2_000_000
STEPS = 850
FRAMES = 15
SPEC = mj.mjtState.mjSTATE_INTEGRATION


def sample(world):
    buf = np.empty(mj.mj_stateSize(world.model, SPEC))
    mj.mj_getState(world.model, world.data, buf, SPEC)
    return buf


class Camera(World):
    def __init__(self, world, actor, origin):
        self.model = world.model
        self.data = mj.MjData(self.model)
        self._renderer = None
        self.actor = actor
        self.origin = origin
        self.stopped = False

    def compute(self, state, index, pending):
        mj.mj_setState(self.model, self.data, state, SPEC)
        mj.mj_forward(self.model, self.data)
        t = self.origin + index
        if pending and not self.stopped:
            self.stopped = True
            self.actor.interrupt(t)
        rgb = self.view()
        shot = measure(t, t, rgb)
        actual = self.read()
        proposal = self.actor.advance(t, actual, shot, rgb)
        return dict(
            frame=index,
            image=shot.fingerprint,
            feedback=actual.tolist(),
            proposal=proposal.tolist(),
        )


def move(world, action):
    world.data.ctrl[:] = [*action, action[-1]]
    mj.mj_step(world.model, world.data)


def listening(channel):
    if channel.error:
        raise channel.error
    return any(x[0] == "onset" for x in channel.inbox)


def live(world, camera, mode, stall, feed):
    channel = feed.channel
    tx = []
    rx = []
    failures = []
    # The camera reads the latest *completed* immutable state. Only the physics
    # worker writes world.data. The camera uses its own MjData throughout.
    state = sample(world)
    latest = 0
    servo = Servo(mode, camera.actor.command.tolist())
    begin = monotonic_ns()

    def drive():
        nonlocal state, latest
        try:
            for i in range(STEPS):
                wait_until(begin + i * STEP_NS)
                q = world.read().tolist()
                poses = world.truth().tolist()
                with channel.lock:
                    pkg = tx[-1] if tx else None
                    active = listening(channel)
                    action = servo.apply(pkg, active, q)
                    at = monotonic_ns()
                move(world, action)
                new = sample(world)
                with channel.lock:
                    state = new
                    latest = i + 1
                    end = monotonic_ns()
                rx.append(
                    dict(
                        at=at,
                        end=end,
                        frame=servo.last,
                        audio=active,
                        held=servo.held,
                        action=action,
                        feedback=q,
                        poses=poses,
                    )
                )
        except BaseException as exc:
            failures.append(exc)

    worker = Thread(target=drive)
    worker.start()
    try:
        for i in range(FRAMES):
            wait_until(tx[-1]["start"] + PERIOD_NS if tx else begin)
            with channel.lock:
                buf = state
                picked = latest
                heard = listening(channel)
                start = monotonic_ns()
            proposal = camera.compute(buf, i, heard)
            ready = monotonic_ns()
            if i == 4:
                wait_until(ready + stall * 1_000_000)
            with channel.lock:
                hold = listening(channel)
                sent = monotonic_ns()
                tx.append(
                    dict(
                        **proposal,
                        start=start,
                        sample=picked,
                        ready=ready,
                        sent=sent,
                        heard=heard,
                        hold=hold,
                    )
                )
    finally:
        worker.join()
    if failures:
        raise failures[0]
    return dict(begin=begin, frames=tx, motor=rx)


def replay_motion(world, camera, record):
    """Rebuild all shots from the state that had been published at exposure."""
    servo = Servo(record["mode"], camera.actor.command.tolist())
    frames = record["frames"]
    pos = 0
    for i, row in enumerate([*record["motor"], None]):
        while pos < len(frames) and frames[pos]["sample"] == i:
            frame = frames[pos]
            got = camera.compute(sample(world), pos, frame["heard"])
            if any(frame[k] != v for k, v in got.items()):
                raise ValueError(f"Different image, observation or proposal at {pos}")
            pos += 1
        if row is None:
            break
        frame = frames[row["frame"]] if row["frame"] >= 0 else None
        q = world.read().tolist()
        action = servo.apply(frame, row["audio"], q)
        if (
            action != row["action"]
            or row["held"] != servo.held
            or row["feedback"] != q
            or world.truth().tolist() != row["poses"]
        ):
            raise ValueError(f"Different motor input or motion at {i}")
        move(world, action)
    if pos != len(frames):
        raise ValueError("Unreplayed observation")


def run(item, prior, desc, mode, samples, decoder, replay=None):
    with Apparatus(item.case.layout) as world:
        actor, origin = resume(world, item, prior)
        if round(world.model.opt.timestep * 1e9) != STEP_NS:
            raise ValueError("Different physics rate")
        prefix = digest(
            [actor.events, actor.command.tolist(), sample(world).tolist(), origin]
        )
        initial = actor.command.tolist()
        with Camera(world, actor, origin) as camera:
            if replay is not None:
                replay_motion(world, camera, replay)
                if (
                    prefix != replay["prefix"]
                    or origin != replay["origin"]
                    or initial != replay["initial"]
                    or digest(actor.events) != digest(replay["events"])
                    or digest(sample(world).tolist()) != replay["last"]
                ):
                    raise ValueError(
                        "Different prefix, controller history or final state"
                    )
                return
            with voice(decoder, samples, desc["offset"], None) as feed:
                result = live(world, camera, mode, desc["stall"], feed)
            return dict(
                mode=mode,
                origin=origin,
                prefix=prefix,
                initial=initial,
                **result,
                events=actor.events,
                audio=feed.evidence(),
                last=digest(sample(world).tolist()),
            )
