"""Keep observing during interpretation. Reuse a measured park, never a previous goal."""

import numpy as np

from rua_live.controller import Controller as Live
from rua_pending.AgentPending.gate import hands_open
from rua_reentry.controller import survey_target
from rua_spancheck import planner
from rua_steady.controller import Confirmation


def already_clear(state, arm, requested):
    """Require this arm to already be at its safe, resolved survey pose."""
    target = survey_target(arm, "park", requested)
    if not hands_open(state) or not np.array_equal(arm.home, target):
        return False
    measured, _ = arm.measured(state)
    return bool(np.max(np.abs(measured - target)) < 0.006)


class Controller(Confirmation, Live):
    def __init__(self, *args, read_request=planner.decide, **kwargs):
        super().__init__(*args, read_request=read_request, **kwargs)

    def sample(self, obs):
        # Preserve the exact frames. Compression is done offline, outside
        # the servo path, even on a tick with multiple sensor checks.
        if self.t not in self.snapshots:
            with (self.folder / f"rgb-{self.t:04d}.npz").open("xb") as f:
                np.savez(f, **{k: v["color"] for k, v in obs["vision"].items()})
            self.snapshots.add(self.t)

    def drive(self, obs, arm, phase, target, grip, **kwargs):
        if (
            phase == "park"
            and self.choice == "G"
            and already_clear(obs["state"], arm, target)
        ):
            # The selector has just observed a sequence of stable postures.
            # Commit one further hold before using a new planning frame.
            kwargs["dwell"] = 0 if self.parked else 1
            self.mark("reuse_park", side=arm.side, dwell=kwargs["dwell"])
        return (yield from super().drive(obs, arm, phase, target, grip, **kwargs))
