"""Reserve a view of the free surface before picking up a second object."""

import numpy as np

from control import limit
from world import HOME
from rua_relative.driver import Driver


class Survey(Driver):
    """The next destination may change while holding, when the view is blocked.

    Move the open hand away from the predicted landmark before committing to
    the next grasp. All area checks still run on the new calibrated RGB-D shot.
    """

    def advance(self, tick, actual, shot=None, image=None, wrist=None):
        if self.state == "between":
            self.tick = tick
            if self.holding or actual[2] < 0.14 or actual[6] < 0.045:
                self.stop("Cannot survey without an open, elevated hand")
                return self.command.copy()
            self.station = np.array(HOME)
            key = self.move.origin
            self.station[0] = -0.265 if self.reference[key][0] >= 0 else 0.265
            self.state = "survey"
            self.log("survey", goal=self.station.tolist())
        if self.state == "survey":
            self.tick = tick
            if tick - self.start > 38:
                self.stop("Unsettled hand during survey")
                return self.command.copy()
            self.command = limit(self.command, self.station)
            if np.max(np.abs(actual - self.station)) < 0.0035 and np.allclose(
                self.command, self.station
            ):
                self.state = "ready"
                self.log("survey_ready")
            return self.command.copy()
        return super().advance(tick, actual, shot, image, wrist)
