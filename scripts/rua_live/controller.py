"""Keep the synchronous one-command transport but move inference off the servo thread."""

from concurrent.futures import Future
import json
from threading import Thread
from time import monotonic_ns

import numpy as np

from rua_anchor.controller import hold
from rua_dojo.arm import Blocked
from rua_guarded.controller import Controller as Guarded
from rua_layout import board
from rua_pact import planner
from rua_revision.checkpoint import profile
from rua_surface.controller import frame
from .watch import Watch, comparable


class Controller(Guarded):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.parked = set()
        self.pending = False
        self.overview = None
        self.journal = self.folder / "jobs.jsonl"
        self.revoked = (self.folder / "revoked").exists

    def sample(self, obs):
        # No JPEG approximation. Keep the extra in-flight frames uncompressed
        # locally to avoid adding compression time to the visual servo.
        if self.pending and self.t not in self.snapshots:
            with (self.folder / f"rgb-{self.t:04d}.npz").open("xb") as f:
                np.savez(f, **{k: v["color"] for k, v in obs["vision"].items()})
            self.snapshots.add(self.t)
        else:
            super().sample(obs)

    def start(self, role, rgb, scene):
        future = Future()
        tick = self.t
        words = self.instruction
        model = profile(self.release)
        reader = self.read_request
        choose = self.open_menu

        def call():
            record = dict(role=role, tick=tick, started=monotonic_ns())
            try:
                if role == "select":
                    result = choose(rgb, words, model)
                    record.update(response=result)
                else:
                    result = reader(rgb, scene, words, model, revoked=self.revoked)
                    record.update(responses=result[1])
                record.update(ended=monotonic_ns(), revoked=self.revoked())
                with self.journal.open("a") as out:
                    print(
                        json.dumps(record, allow_nan=False, ensure_ascii=False),
                        file=out,
                        flush=True,
                    )
                future.set_result(result)
            except Exception as exc:
                future.set_exception(exc)

        # Outbound cue only. The policy never reads the operator's scheduling
        # data. The evaluator sees neither an answer nor a future action here.
        (self.folder / f"asked-{role}").touch(exist_ok=False)
        Thread(target=call, daemon=True, name="local-" + role).start()
        return future

    def ready(self, job):
        return job.done()

    def listen(self, obs, role, scene=None):
        origin = self.t
        self.pending = True
        self.sample(obs)
        image = frame(obs).copy()
        guard = Watch.begin(obs["state"], image)
        job = self.start(role, image, scene)
        self.phase = "waiting_" + role
        self.mark("submitted", role=role)
        try:
            while True:
                start = monotonic_ns()
                evidence = guard.look(obs["state"], frame(obs))
                self.mark(
                    "watch",
                    role=role,
                    origin=origin,
                    **evidence,
                    elapsed_ms=(monotonic_ns() - start) / 1e6,
                )
                if not evidence["stable"]:
                    raise Blocked("Scene or posture changed while inference was open")
                if self.revoked():
                    raise Blocked("Superseded during observation")
                if self.ready(job):
                    value = job.result()
                    self.mark("received", role=role, origin=origin)
                    return obs, value
                # Do not drift while a new input is being processed. These are
                # recorded holds, never counted as new purposeful motion.
                obs = yield hold(obs["state"])
        finally:
            self.pending = False

    def run(self, obs):
        if planner.veto(self.instruction):
            yield from super().run(obs)
            return
        obs, reply = yield from self.listen(obs, "select")
        original = self.open_menu
        self.open_menu = lambda *_: reply
        try:
            yield from super().run(obs)
        finally:
            self.open_menu = original

    def drive(self, obs, arm, phase, target, grip, **kwargs):
        obs = yield from super().drive(obs, arm, phase, target, grip, **kwargs)
        if phase == "park" and self.choice == "G":
            self.parked.add(arm.side)
            if len(self.parked) == 2:
                self.sample(obs)
                scene = board.perceive(frame(obs))
                self.mark("survey_frame", **scene.dump())
                obs, (plan, receipts) = yield from self.listen(obs, "plan", scene)
                # Reconstruct the board in the latest frame before any contact.
                # Rebuild the request signatures too. A change of available
                # options cannot silently authorize a different movement.
                reader = self.read_request

                def observed(rgb, current, words, model, *, revoked):
                    if not comparable(scene, current):
                        raise Blocked("Layout changed during planning")
                    board.verify(rgb, scene, scene.state)
                    try:
                        confirmed, used = reader(
                            rgb, current, words, model, log=receipts, revoked=revoked
                        )
                    except (KeyError, ValueError) as exc:
                        raise Blocked(
                            "Proposal no longer binds to the same view"
                        ) from exc
                    if confirmed != plan or used != receipts:
                        raise Blocked("Reinterpreted stale plan")
                    return confirmed, used

                self.read_request = observed
        return obs
