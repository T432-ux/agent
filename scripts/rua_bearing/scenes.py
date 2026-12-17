"""Generate exogenous motion without assigning a desired direction to the actor."""

from itertools import groupby
from math import cos, sin, radians
import random

from world import Layout, Item
from rua_relative.cases import Scenario, AXES, language
from rua_echo.scenes import make, Scene, spoken

SEED = 875413
PARTS = ("pilot", "new", "transfer", "novel")
MODES = ("axis", "vector")


def turn(axis, degrees):
    a = radians(degrees)
    x, y = axis
    return (x * cos(a) - y * sin(a), y * cos(a) + x * sin(a))


def novel():
    rng = random.Random(SEED)
    all_rows = []
    for i in range(12):
        forward = ("R", "D", "L", "U")[i % 4]
        basis = AXES[forward]
        side = turn(basis, 90)

        def xy(x, y):
            return tuple(
                x * u + y * v + rng.uniform(-0.003, 0.003) for u, v in zip(basis, side)
            )

        n = rng.choice((14, 15, 16))
        poses = [xy(-n / 100, 0), xy(-0.180, -0.169), xy(0.193, -0.008)]
        hues = rng.sample(
            ("blue", "purple", "yellow", "green", "red", "orange", "cyan", "pink"), 3
        )
        parts = []
        for j, (color, pos) in enumerate(zip(hues, poses, strict=True)):
            width = rng.uniform(0.019, 0.021)
            kind = ("box", "cylinder", "octagon")[(i + j) % 3]
            half = (
                width,
                width if kind == "cylinder" else width + 0.006,
                rng.uniform(0.021, 0.023),
            )
            parts.append(Item(color, pos, half, rng.uniform(-0.29, 0.29), kind))
        ids = list(range(3))
        rng.shuffle(ids)
        a, b = ids.index(0), ids.index(1)
        layout = Layout(tuple(parts[k] for k in ids), ())
        first = (a, a, forward, n)
        initial_side = next(
            k for k, x in AXES.items() if sum(u * v for u, v in zip(x, side)) > 0.99
        )
        second = (b, a, initial_side, 12)
        text, _ = language(layout.pieces, first, second, (), False, True)
        # Absolute angles are properties of the fixture. The task asks about
        # the subsequent movement of a real, free body, not the pushing rod.
        theta = rng.choice((-1, 1)) * (17, 27, 37)[(i // 2) % 3]
        outgoing = turn(side, theta)
        returning = turn(outgoing, 180 + rng.choice((-9, 0, 9)))
        cm = rng.choice((14, 15, 16))
        when = rng.choice((7, 8, 9))
        later = when + rng.choice((14, 15, 16))
        use = ("first", "last")[i % 2]
        options = [
            ("out", use),
            ("mirror", use),
            ("reword", "first" if use == "last" else "last"),
            ("single", use),
            ("pause", "pause"),
        ]
        rng.shuffle(options)
        for variant, choice in options:
            msg = spoken(choice, cm, i, "transfer" if i % 3 == 2 else "new")
            sign = -1 if variant == "mirror" else 1
            motion = tuple(
                (start, tuple(0.81 * sign * x for x in axis))
                for start, axis in ((when, outgoing), (later, returning))
            )
            if variant == "single":
                motion = motion[:1]
            case = Scenario(
                layout,
                "pause" if choice == "pause" else "both",
                text,
                msg,
                first,
                second,
                (b, a, "measured", cm),
                motion[0][1],
                len(all_rows),
                "novel",
            )
            all_rows.append(
                Scene(
                    case,
                    i,
                    variant,
                    1 + i % 3,
                    (0.96, 1.02, 0.93)[i % 3],
                    choice,
                    motion,
                )
            )
    return all_rows


def groups(part):
    if part not in PARTS:
        raise ValueError("Unknown scene collection")
    entries = novel() if part == "novel" else make(part)
    return [list(block) for _, block in groupby(entries, lambda c: c.layout_index)]


def order(item):
    return MODES if item.case.index % 2 == 0 else MODES[::-1]
