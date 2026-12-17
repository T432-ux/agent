"""Private experimental fixtures. The motion policy never receives these definitions."""

from dataclasses import asdict, dataclass, replace
import random

import numpy as np

from cases import suite
from world import Layout

SEEDS = {"development": 812043, "new": 812057, "shift": 812111}
ARMS = {
    "endpoints": ("endpoints", False, ("return", "order", "still")),
    "clip": ("clip", False, ("return", "order", "still")),
    "tracks": ("tracks", False, ("return", "order", "still")),
    "unfiltered": ("endpoints", False, ("present", "absent")),
    "checked": ("endpoints", False, ("present", "absent")),
    "halt": ("endpoints", False, ("plain", "slip", "twice")),
    "retry": ("endpoints", True, ("plain", "slip", "twice")),
}


@dataclass(frozen=True)
class Example:
    name: str
    family: str
    instruction: str
    layout: Layout
    pick: int | None
    tray: int | None
    order: tuple = ()
    lag: int = 0
    update: str = ""

    def describe(self):
        return asdict(self)


def scenarios(split):
    rng = random.Random(SEEDS[split])
    # New placements and language. No test is named by an object or asset ID.
    bank = (
        "development"
        if split == "development"
        else ("reserve" if split == "new" else "extension")
    )
    for idx, case in enumerate(c for c in suite(bank) if c.family == "static"):
        a, b, c = rng.sample(range(3), 3)
        patches = []
        for k, p in enumerate(case.layout.pieces):
            yaw = rng.uniform(-0.28, 0.28) if p.shape == "box" else 0
            patches.append(
                replace(
                    p,
                    xy=(
                        (-0.19, 0, 0.19)[k] + rng.uniform(-0.016, 0.016),
                        rng.uniform(-0.099, -0.053),
                    ),
                    yaw=yaw,
                )
            )
        layout = Layout(tuple(patches), case.layout.trays)
        tray = rng.randrange(2)
        dest = layout.trays[tray].color

        def example(family, tag, question, pick, **kwargs):
            return Example(
                f"{split}-{idx}-{family}{tag}",
                family,
                question,
                layout,
                pick,
                tray if pick is not None else None,
                **kwargs,
            )

        # Each color in a cluster can be present or absent. The policy sees
        # no cluster, palette or simulator-side object identity.
        bins = [
            ("red", "pink", "purple", "blue"),
            ("green", "cyan", "orange", "yellow"),
        ]
        for group in range(2):
            colors = list(bins[group])
            missing = colors.pop(idx % len(colors))
            rng.shuffle(colors)
            tray_colors = rng.sample(bins[1 - group], 2)
            variants = Layout(
                tuple(replace(p, color=colors[i]) for i, p in enumerate(patches)),
                tuple(
                    replace(p, color=tray_colors[i]) for i, p in enumerate(layout.trays)
                ),
            )
            for family, color, which in (
                ("present", colors[a], a),
                ("absent", missing, None),
            ):
                text = f"Put the {color} piece into the {tray_colors[tray]} tray. If not present, do nothing."
                yield replace(example(family, str(group), text, which), layout=variants)
        motion = f"Put the piece that moved out and back into the {dest} tray. If none moved, do nothing."
        sequence = f"Two pieces took turns moving out and back. Put the SECOND one that moved into the {dest} tray."
        for tag, first, last in (("a", a, b), ("b", b, a)):
            yield example("return", tag, motion, first, order=(first,))
            yield example("order", tag, sequence, last, order=(first, last))
        yield example("still", "", motion, None)
        for tag, who in (("a", a), ("b", b), ("c", c)):
            command = f"Put the {patches[who].color} piece into the {dest} tray."
            yield example("plain", tag, command, who)
            yield example("slip", tag, command, who, lag=(idx + who) % 3)
            if tag == "a":
                yield example("twice", tag, command, who, lag=1)


def preface(case, w):
    # Simulated cue before the instruction. Same first, middle and terminal
    # state for opposite orders. Never reset state after the instruction.
    tick = w.clock
    if tick in (6, 12):
        w.synchronize()
    if not case.order or not 0 < tick < 12 or tick == 6:
        return
    part = tick // 6
    if part >= len(case.order):
        return
    selected = case.order[part]
    x, y = case.layout.pieces[selected].xy
    fraction = 1 - abs(3 - tick % 6) / 3
    w.intervention(selected, (x, y + 0.082 * fraction))


class Friction:
    """A four-cycle reduction in pad friction. Never touch a body pose or jaw state."""

    def __init__(self, world, case):
        self.case = case
        self.model = world.model
        self.pad = [int(self.model.body(s).geomadr[0]) for s in ("left", "right")]
        self.base = self.model.geom_friction[self.pad].copy()
        self.elapsed = 0
        self.restore = None
        self.bouts = 0
        self.log = []

    def before_step(self, tick, phase):
        if tick == self.restore:
            self.model.geom_friction[self.pad] = self.base
            self.log.append([tick, "restore"])
            self.restore = None
        limit = {"slip": 1, "twice": 2}.get(self.case.family, 0)
        if phase != "carry":
            self.elapsed = 0
        else:
            if (
                self.elapsed == self.case.lag
                and self.bouts < limit
                and self.restore is None
            ):
                self.model.geom_friction[self.pad] = self.base * 0.001
                self.bouts += 1
                self.log.append([tick, "slippery"])
                self.restore = tick + 4
            self.elapsed += 1
        expected = self.base if self.restore is None else self.base * 0.001
        if not np.array_equal(self.model.geom_friction[self.pad], expected):
            raise RuntimeError("Unexpected friction")
