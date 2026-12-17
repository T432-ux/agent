"""Test two settling strategies with identical rotational contact geometry."""

import numpy as np

from articulation import Contact
from catalog import bind
from commands import parse
from servo import MotionStop, Refusal
from simulator import BudgetStop

MODES = ("direct", "ramp", "dwell")
WAIT = [0.0] * 6 + [-1.0]


class Rotation(Contact):
    def __init__(self, mode, state, advance):
        if mode not in MODES:
            raise ValueError("Unknown settling strategy")
        super().__init__(state, advance, None)
        self.mode = mode
        self.start = None

    def drive(self, target, yaw, close, phase, **kwargs):
        if phase == "close":
            self.start = yaw
        if phase == "turn":
            if self.start is None or not close:
                raise MotionStop("No tracked turning contact")
            if self.mode == "ramp":
                for angle in np.linspace(self.start, yaw, 16)[1:-1]:
                    super().drive(
                        target, angle, True, "sweep", tolerance=0.010, limit=2
                    )
            super().drive(target, yaw, close, phase, **kwargs)
            if self.mode == "dwell":
                super().drive(target, yaw, True, "damp", sustain=8, tolerance=0.010)
            return
        super().drive(target, yaw, close, phase, **kwargs)


def rotate(mode, initial, checked, command, state, advance):
    """Only the two measured scenes and chosen command are available."""
    servo = Rotation(mode, state, advance)
    record = dict(status="declined", reason=None, marks=servo.marks)
    try:
        actions = parse(command, initial.items)
        if len(actions) != 1 or actions[0][0] not in ("T", "F"):
            raise Refusal("Need a single selected turn")
        op, key = actions[0]
        if abs(initial.table - checked.table) > 0.004:
            raise Refusal("Changed surface")
        ref, local = bind(checked, initial.items[key])
        record["ref"] = ref
        home = state()[:3].copy()
        servo.rotate(checked, local, 1 if op == "T" else -1)
        servo.drive(home, 0.0, False, "clear", tolerance=0.010, sustain=10)
        for _ in range(20):
            advance(WAIT, "settle_after")
        record["status"] = "returned"
    except (Refusal, MotionStop, BudgetStop) as exc:
        record.update(status=type(exc).__name__, reason=str(exc))
    return record
