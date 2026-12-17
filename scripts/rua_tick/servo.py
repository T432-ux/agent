"""Sample-and-hold at the input to a simulated position controller."""

from math import isfinite
import numpy as np

from control import limit
from world import HI, LO

MODES = ("frame", "tick", "capture")


def checked(values):
    if len(values) != 7 or not all(
        isfinite(v) and a <= v <= b for v, a, b in zip(values, LO, HI, strict=True)
    ):
        raise ValueError("Invalid simulated position target")
    return list(values)


class Servo:
    def __init__(self, mode, initial):
        if mode not in MODES:
            raise ValueError("Unknown simulated hold")
        self.mode = mode
        self.action = checked(initial)
        self.held = False
        self.last = -1

    def apply(self, package, audio, encoders):
        # 'audio' is the inbox as seen before stepping, independent of the camera.
        stop = self.mode != "frame" and audio
        if package is not None:
            if package["frame"] < self.last:
                raise ValueError("Out of order")
            self.last = package["frame"]
            stop |= package["hold"]
        if not self.held:
            if stop:
                self.held = True
                if self.mode == "capture":
                    goal = np.array(self.action, dtype=float)
                    goal[:2] = np.clip(encoders[:2], LO[:2], HI[:2])
                    self.action = checked(limit(np.asarray(self.action), goal).tolist())
            elif package is not None:
                self.action = checked(package["proposal"])
        return self.action.copy()
