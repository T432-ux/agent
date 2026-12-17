"""Independent disturbances in simulation. The policy receives no fixture data."""

from math import cos, sin, pi
import random

from rua_slide.fixture import SHAPES, COLORS, Trial

EVENTS = (
    "still",
    "early_translation",
    "late_translation",
    "early_rotation",
    "late_rotation",
)
# Four extra, asymmetric rectilinear silhouettes, in millimetres.
MORE = {
    "bracket": ((-32, 0, 24, 96), (12, -35, 64, 26), (2, 35, 44, 26)),
    "fork": ((0, -32, 88, 24), (19, 6, 22, 52), (-30, 17, 22, 74)),
    "hood": ((-38, -12, 22, 54), (0, 27, 98, 24), (27, 2, 30, 26)),
    "notch": ((-25, 0, 36, 92), (9, 8, 32, 32), (35, 18, 20, 56)),
}


def cases(split):
    rng = random.Random({"dev": 919911, "new": 718599}[split])
    names = (
        ["crossbar", "angle"]
        if split == "dev"
        else ["seat", "steps", "side", "upper", *MORE]
    )
    for i, shape in enumerate(names):
        for j in range(len(EVENTS)):
            event = EVENTS[(i + j) % len(EVENTS)]
            theta = rng.uniform(-pi, pi)
            turn = rng.choice([-1, 1]) * rng.uniform(0.13, 2.79)
            slope = rng.uniform(-0.56, 0.56) + (pi if rng.randrange(2) else 0)
            radius = rng.uniform(0.086, 0.095)
            x, y = radius * cos(slope), radius * sin(slope)
            dx, dy = rng.uniform(-0.017, 0.017), rng.uniform(-0.017, 0.017)
            c = dict(
                name=f"{split}-{shape}-{event}",
                shape=shape,
                boxes=(SHAPES | MORE)[shape],
                start=[dx - x, dy - y, theta],
                goal=[dx + x, dy + y, theta + turn],
                height=rng.uniform(0.023, 0.034),
                density=rng.uniform(490, 810),
                friction=rng.uniform(0.6, 1.14),
                grip=rng.uniform(0.89, 1.45),
                colour=rng.choice(COLORS),
            )
            # A brief, known change of momentum. No teleport, no control over its
            # final pose. Use equal simulated times and velocities across the pair.
            push = rng.choice([-1, 1]) * rng.uniform(0.65, 0.80)
            delta = [0.0, 0.0, 0.0]
            if event.endswith("translation"):
                delta = [-sin(slope) * push, cos(slope) * push, 0.0]
            elif event.endswith("rotation"):
                delta[2] = rng.choice([-1, 1]) * rng.uniform(15.0, 20.0)
            c.update(
                event=event,
                impulse_at=None
                if event == "still"
                else (0 if event.startswith("early") else 7),
                velocity=delta,
            )
            yield c


class Moving(Trial):
    def __init__(self, case):
        super().__init__(case)
        self.at = case["impulse_at"]
        self.kick = case["velocity"]

    def advance(self, q):
        if self.clock == self.at:
            self.data.qvel[[0, 1, 5]] += self.kick
        return super().advance(q)
