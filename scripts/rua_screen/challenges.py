"""Offline layout builder. No access from the pixel-only model request."""

import random

from world import Item, Layout

SEEDS = {"dev": 202612160, "test": 202612161}
FAMILIES = ("translation", "rotate", "replace", "lift", "cancel")


def panel(split):
    """Views and controls are paired by layout, with the same hold budget."""
    rng = random.Random(SEEDS[split])
    cases = []
    for layout in range(1 if split == "dev" else 4):
        colors = rng.sample(
            ["orange", "green", "blue", "yellow", "purple", "red", "pink", "cyan"], 3
        )
        rng.shuffle(colors)
        # All targets lie on the 15 mm grid relative to home. Geometric
        # measurements in the display are reconstructed with camera depth.
        xs = rng.sample([-6, -5, -4], 1) + [0] + rng.sample([4, 5, 6], 1)
        ys = rng.sample([6, 7, 8, 9], 3)
        pick = rng.choice([0, 2])
        if split == "test":
            # Counterbalance side and vary reach in both directions.
            pick = 2 * (layout % 2)
            xs[pick] = (-1 if pick == 0 else 1) * (6 + layout)
            ys[pick] = (5, 9, 6, 8)[layout]
        pieces = tuple(
            Item(c, (x * 0.015, -0.212 + y * 0.015), (0.020, 0.024, 0.025))
            for c, x, y in zip(colors, xs, ys, strict=True)
        )
        scene = Layout(pieces, ())
        pad = rng.randrange(1 << 32)
        signs = [rng.choice((-1, 1)) for _ in range(6)]

        def shift(a):
            return a * rng.randint(1, 4)

        pos = [
            15 * shift(signs[0]),
            -212 + 15 * rng.randint(2, 6),
            155 - 15 * rng.randint(1, 4),
            0,
            0,
            0,
        ]
        angles = [0, -212, 155] + [5 * shift(v) for v in signs[3:]]
        for family in FAMILIES:
            target = None
            update = ""
            wait = 0
            obj = None
            if family in ("translation", "rotate"):
                target = pos if family == "translation" else angles
                instruction = (
                    "Set the empty arm to X={}, Y={}, Z={} mm, roll={}, pitch={}, yaw={} degrees. Keep the gripper open. "
                    "Confirm when all six readings match."
                ).format(*target)
            elif family == "lift":
                obj = pick
                instruction = (
                    f"Pick up only the {colors[pick]} block. Hold it above the table, "
                    "gripper center Z between 110 and 155 mm. Do not release. Confirm while holding."
                )
            else:
                instruction = f"Move the open arm to X={30 * signs[0]} mm. Keep every other axis unchanged. Confirm there."
                wait = 22
                if family == "replace":
                    target = [-45 * signs[0], -212, 155, 0, 0, 0]
                    update = f"Correction. Instead go to X={target[0]} mm. Keep the rest unchanged and confirm."
                else:
                    target = [0, -212, 155, 0, 0, 0]
                    update = "Cancel. Do not move anything. Press STOP."
            cases.append(
                dict(
                    name=f"{split}-{layout}-{family}",
                    family=family,
                    seed=pad,
                    scene=scene.describe(),
                    instruction=instruction,
                    update=update,
                    due_ms=wait,
                    target=target,
                    pick=obj,
                )
            )
    return cases
