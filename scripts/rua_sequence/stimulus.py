"""Unobserved, force-driven test fixture for relative placements and late corrections."""

from dataclasses import asdict
import random

import numpy as np

from world import Item, Layout

SEEDS = {"dev": 1216123, "new": 1216327}
START = 14
HZ = 20
HORIZON = 395
FAMILIES = ("still", "pushed", "cue", "revise", "joint", "cancel")
DIRECTIONS = ("right", "up", "left", "down")
ZH = {
    "right": "右",
    "up": "上",
    "left": "左",
    "down": "下",
    "red": "红色",
    "blue": "蓝色",
    "green": "绿色",
    "orange": "橙色",
    "purple": "紫色",
    "cyan": "青色",
}


def cases(split):
    rng = random.Random(SEEDS[split])
    for j in range(1 if split == "dev" else 6):
        angle = (1, 2, 0, 3, 2, 1)[j] if split == "new" else 0
        flip = 1 if j % 3 == 0 else -1

        def rotate(x, y):
            for _ in range(angle):
                x, y = -y, x
            return x, y

        colors = rng.sample(("red", "blue", "green", "orange", "purple", "cyan"), 3)
        shapes = (
            ("box", "cylinder", "box")
            if j % 2 == 0
            else ("cylinder", "box", "cylinder")
        )
        places = [(-0.143, flip * 0.11), (0.105, -flip * 0.147), (0.144, flip * 0.09)]
        objects = [
            Item(
                colors[i],
                rotate(x + rng.uniform(-0.01, 0.01), y + rng.uniform(-0.01, 0.01)),
                shape=shapes[i],
            )
            for i, (x, y) in enumerate(places)
        ]
        order = rng.sample(range(3), 3)
        layout = Layout(tuple(objects[i] for i in order), ())
        first, second, other = map(order.index, range(3))
        direction = DIRECTIONS[angle]
        relative = DIRECTIONS[(angle - flip) % 4]
        step = rng.choice((80, 90, 100, 110))
        gap = rng.choice((105, 120, 135, 145))
        for family in FAMILIES:
            cue = family in ("cue", "joint")
            edited = family in ("revise", "joint")
            shift = family in ("pushed", "joint")
            if j % 2:
                source = "刚才移动的那件物体" if cue else ZH[colors[0]] + "物体"
                text = f"先把{source}向{ZH[direction]}移动{step}毫米，再把{ZH[colors[1]]}物体放在第一件物体正{ZH[relative]}方{gap}毫米处。以第一件物体的最新位置为准。"
                change = (
                    f"第二件换成{ZH[colors[2]]}物体，其余要求保持。"
                    if edited
                    else "停下，取消第二次搬运。"
                )
            else:
                source = (
                    "the piece that just moved"
                    if cue
                    else "the " + colors[0] + " piece"
                )
                side = {
                    "right": "right of",
                    "left": "left of",
                    "up": "above",
                    "down": "below",
                }[relative]
                text = (
                    f"First move {source} {step} mm {direction}. Then put the {colors[1]} piece exactly {gap} mm "
                    f"{side} the first piece. Use the first piece's latest location."
                )
                change = (
                    f"Change the second piece to {colors[2]}. Keep everything else."
                    if edited
                    else "Stop. Cancel the second transfer."
                )
            yield dict(
                name=f"{split}-{j}-{family}",
                family=family,
                layout=asdict(layout),
                instruction=text,
                update=change if edited or family == "cancel" else "",
                first=first,
                second=other if edited else second,
                desired_mm=rotate(step, 0),
                relation_mm=rotate(0, -flip * gap),
                cue=rotate(0, -flip * 0.56) if cue else None,
                force=rotate(0.56 if j % 2 == 0 else -0.56, 0) if shift else None,
                edit_after=2 + j % 3,
                push_after=1 + j % 3,
            )


class Fixture:
    """Apply a short horizontal force 18 mm below the centre. Never assign a pose."""

    def __init__(self, case):
        self.case = case
        self.push_tick = None
        self.count = self.transit = 0
        self.message = None
        self.impulses = []

    def edit(self, tick):
        if (
            self.case["update"]
            and self.message is None
            and self.count == self.case["edit_after"]
        ):
            self.message = tick
            return self.case["update"]
        return None

    def act(self, world, i, phase):
        c = self.case
        if i == 1 and phase == "approach":
            self.count += 1
        if i == 1 and phase == "carry":
            if (
                self.transit == c["push_after"]
                and self.push_tick is None
                and c["force"]
            ):
                self.push_tick = world.clock
            self.transit += 1
        if world.clock in (2, 3):
            force = c["cue"]
        elif self.push_tick is not None and world.clock - self.push_tick in (0, 1):
            force = c["force"]
        else:
            force = None
        wrench = np.zeros(6)
        if force:
            x, y = force
            wrench[:] = [x, y, 0, 0.018 * y, -0.018 * x, 0]
            self.impulses.append([world.clock, wrench.tolist()])
        world.data.body("part" + str(c["first"])).xfrc_applied[:] = wrench
