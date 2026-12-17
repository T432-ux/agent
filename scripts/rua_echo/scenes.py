"""Private schedules and independent layouts for spoken corrections in transit."""

from dataclasses import dataclass, asdict
from math import dist
import random

from world import Item, Layout
from rua_relative.cases import AXES, Scenario, language, shift

SPLITS = {"pilot": (474961, 2), "new": (475163, 6), "transfer": (475277, 4)}
# No clip marks or requested slots are exposed to the listener.
CM = {14: "十四", 15: "十五", 16: "十六"}


@dataclass(frozen=True)
class Scene:
    case: Scenario
    layout_index: int
    variant: str
    voice: int
    speed: float
    which: str
    motion: tuple

    def dump(self):
        return asdict(self)


def spoken(which, cm, layout, part):
    if which == "pause":
        return ("取消这一步，保持不动。", "暂停，别把它放下。")[layout % 2]
    name = "第一次" if which == "first" else "最后一次"
    if part == "transfer":
        return f"看它{name}往哪儿移动，就往那边放{CM[cm]}厘米。"
    if layout % 2:
        return f"顺着它{name}移动的方向，距离改成{CM[cm]}厘米。"
    return f"按它{name}移动的方向，距离是{CM[cm]}厘米。"


def make(part):
    seed, n = SPLITS[part]
    rng = random.Random(seed)
    rows = []
    for group in range(n):
        front = ("R", "U", "L", "D")[(group + (2 if part == "transfer" else 0)) % 4]
        forward = AXES[front]
        lateral = rng.choice((-1, 1))
        side = (-forward[1] * lateral, forward[0] * lateral)

        def at(x, y):
            return tuple(
                u * x + v * y + rng.uniform(-0.004, 0.004)
                for u, v in zip(forward, side)
            )

        def label(sign):
            return next(
                k for k, v in AXES.items() if tuple(x * sign for x in side) == v
            )

        hues = (
            ["green", "blue", "red", "yellow", "purple"]
            if part != "transfer"
            else ["purple", "cyan", "orange", "pink", "green"]
        )
        colors = rng.sample(hues, 3)
        start = rng.choice((14, 15, 16))
        xy = [at(-start / 100, 0), at(-0.16, -0.163), at(0.177, 0.15)]
        parts = []
        for i, p in enumerate(xy):
            r = rng.uniform(0.0188, 0.021)
            form = (
                "octagon"
                if part == "transfer" and i == group % 3
                else ("box", "cylinder")[(group + i) % 2]
            )
            width = (
                r,
                r if form == "cylinder" else r + 0.006,
                rng.uniform(0.021, 0.0235),
            )
            parts.append(Item(colors[i], p, width, rng.uniform(-0.31, 0.31), form))
        ids = list(range(3))
        rng.shuffle(ids)
        a, b = ids.index(0), ids.index(1)
        layout = Layout(tuple(parts[i] for i in ids), ())
        first = (a, a, front, start)
        second = (b, a, label(rng.choice((-1, 1))), 12)
        text, _ = language(layout.pieces, first, second, (), False, True)
        goal = shift(xy[0], front, start)
        assert dist(goal, (0.0, 0.0)) < 0.006
        voice = (0, 4)[group] if part == "pilot" else (1, 2, 3)[group % 3]
        velocity = (0.96, 1.02, 0.93)[group % 3]
        choice = ("first", "last")[group % 2]
        alternate = "first" if choice == "last" else "last"
        spacing = rng.choice((14, 15, 16))
        delay = rng.choice((7, 8, 9))
        later = delay + rng.choice((14, 15, 16))
        kind = [
            ("out", choice, (1, -1)),
            ("mirror", choice, (-1, 1)),
            ("reword", alternate, (1, -1)),
            ("single", choice, (1,)),
            ("pause", "pause", (1, -1)),
        ]
        rng.shuffle(kind)
        for variant, which, signs in kind:
            utterance = spoken(which, spacing, group, part)
            selected = signs[0 if which == "first" else -1]
            new = (b, a, label(selected), spacing)
            final = shift(
                shift(goal, label(1), 4) if variant == "single" else goal, *new[2:]
            )
            assert (
                abs(final[0]) < 0.23
                and abs(final[1]) < 0.214
                and dist(final, xy[2]) > 0.113
            )
            motion = tuple(
                (when, tuple(0.81 * k * sign for k in side))
                for sign, when in zip(signs, (delay, later))
            )
            event = Scenario(
                layout,
                "pause" if which == "pause" else "both",
                text,
                utterance,
                first,
                second,
                new,
                motion[0][1],
                len(rows),
                part,
            )
            rows.append(Scene(event, group, variant, voice, velocity, which, motion))
    return rows
