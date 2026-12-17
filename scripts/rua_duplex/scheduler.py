"""Continue to read observations during a single, revocable visual decision."""

from concurrent.futures import ThreadPoolExecutor
from time import monotonic_ns
import numpy as np

from rua_dialog.supervisor import Supervisor, hold
from rua_dojo.arm import Blocked, SIDES
from rua_dojo_follow.agent import Controller
from rua_runs import store
from .plan import Commit, DISPLAYS, worker

SCHEDULES = ("serial", "overlap")


def launch(folder, tick, image, words, release, display):
    store(folder / "submitted.json", dict(tick=tick, words=words, display=display))
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        return pool.submit(worker, folder, tick, image, words, release, display)
    finally:
        # No waiting in the control loop. Late results only write to this episode.
        pool.shutdown(wait=False)


class Scheduler(Supervisor):
    def __init__(
        self,
        release,
        folder,
        schedule,
        display,
        *,
        submit=launch,
        factory=Controller,
        commit=Commit,
        clock=monotonic_ns,
    ):
        super().__init__(release, folder, "refresh", factory=factory, clock=clock)
        if schedule not in SCHEDULES or display not in DISPLAYS:
            raise ValueError("Unknown visual planning experiment")
        self.schedule = schedule
        self.display = display
        self.submit = submit
        self.commit = commit
        self.future = None
        self.saved = None

    def _new(self):
        # At home the parent attempts to start a new controller. Defer its
        # creation until the fresh observation and the reply can be joined.
        if not self.revised:
            super()._new()

    def _submit(self, row):
        if self.future is not None:
            raise RuntimeError("A revision was already submitted")
        row["submission"] = self.clock()
        self.future = self.submit(
            self.folder, self.tick, self.saved, self.words, self.release, self.display
        )
        self.saved = None

    def _active(self, obs, row):
        if self.revised and self.child is None:
            state = obs["state"]
            for s in SIDES:
                if (
                    state[s + "_ee_joint_state"][0] < 0.98
                    or np.max(
                        np.abs(
                            np.asarray(state[s + "_arm_joint_state"])
                            - self.joint_home[s]
                        )
                    )
                    > 0.025
                ):
                    raise Blocked("Home pose changed before revised dispatch")
            if self.future is None:
                self._submit(row)
            if not self.future.done():
                row.update(event="freeze", pending=True)
                return hold(state)
            reply = self.future.result()
            row["receipt"] = self.clock()
            if reply["words"] != obs["instruction"]:
                raise Blocked("Discarding stale answer")
            self.factory = lambda release, folder: self.commit(release, folder, reply)
            super()._new()
        return super()._active(obs, row)

    def next(self, obs, row):
        # The inherited guard observes stop or change before invoking _active
        # or polling the future, including when a reply completes on this tick.
        command = super().next(obs, row)
        if row["event"] == "freeze" and not row.get("pending"):
            self.saved = obs["vision"]["cam_head"]["color"].copy()
            if self.schedule == "overlap":
                self._submit(row)
        return command
