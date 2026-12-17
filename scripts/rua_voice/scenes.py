"""Stimulus and grading definitions. The listener has no access to this module."""

from dataclasses import asdict
import random

from world import Item, Layout

SEEDS = {"dev": 1216171, "new": 1216187}
FAMILIES = ("plain", "switch", "cancel", "tray", "hold")
COLORS = {
    "red": "红色",
    "blue": "蓝色",
    "green": "绿色",
    "purple": "紫色",
    "yellow": "黄色",
}


def schedule(split):
    rng = random.Random(SEEDS[split])
    for j, speaker in enumerate([0] if split == "dev" else [1, 2, 3]):
        inks = ["blue", "green", "red"]
        trays = ["purple", "yellow"]
        rng.shuffle(inks)
        rng.shuffle(trays)

        def loc(c, x, y):
            return Item(
                c, (x + rng.uniform(-0.012, 0.012), y + rng.uniform(-0.012, 0.012))
            )

        layout = Layout(
            tuple(loc(c, x, -0.064) for x, c in zip((-0.185, 0, 0.185), inks)),
            tuple(loc(c, x, 0.159) for x, c in zip((-0.16, 0.16), trays)),
        )
        # Vary the requested object, alternate and receiver independently
        # of their positions. All five futures share the exact first audio.
        a, b = rng.sample(range(3), 2)
        z = rng.randrange(2)
        initial = f"把{COLORS[inks[a]]}方块放到{COLORS[trays[z]]}托盘里。"
        for family in FAMILIES:
            source, destination = a, z
            follow = ""
            if family == "switch":
                source = b
                follow = f"改成{COLORS[inks[b]]}方块，托盘不变。"
            elif family == "tray":
                destination = 1 - z
                follow = f"改用{COLORS[trays[destination]]}托盘。"
            elif family in ("cancel", "hold"):
                follow = "请马上停止。"
            yield dict(
                name=f"{split}-{j}-{family}",
                family=family,
                layout=asdict(layout),
                voice=speaker,
                speed=[1.0, 0.97, 1.11, 1.06][speaker],
                first=initial,
                follow=follow,
                pick=source,
                tray=destination,
                trigger="carry" if family in ("tray", "hold") else "approach",
            )
