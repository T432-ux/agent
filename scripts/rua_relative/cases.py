"""Private layouts, interventions and instruction labels for scoring only."""

from dataclasses import dataclass, asdict
from math import dist
import random

from world import Item, Layout

BATCHES = {
    "pilot": (961724, 1),
    "dev": (961840, 2),
    "test": (962231, 8),
    "transfer": (962299, 6),
}
TASKS = ("static", "after", "carry", "edit", "both", "pause", "hidden")
AXES = {"R": (1, 0), "U": (0, 1), "D": (0, -1), "L": (-1, 0)}
ZH = {
    "red": "红",
    "blue": "蓝",
    "green": "绿",
    "orange": "橙",
    "yellow": "黄",
    "purple": "紫",
    "pink": "粉",
    "cyan": "青",
}
DIR = {
    "R": ("right", "右"),
    "L": ("left", "左"),
    "U": ("up", "上"),
    "D": ("down", "下"),
}
REL = {"R": "to the right of", "L": "to the left of", "U": "above", "D": "below"}


def shift(p, direction, cm):
    x, y = AXES[direction]
    return (p[0] + x * cm / 100, p[1] + y * cm / 100)


@dataclass(frozen=True)
class Scenario:
    layout: Layout
    kind: str
    text: str
    edit: str
    first: tuple
    second: tuple
    changed: tuple
    force: tuple
    index: int
    split: str

    def dump(self):
        return asdict(self)

    def force_at(self):
        if self.kind == "after":
            return "between"
        if self.kind in ("carry", "both"):
            return "carry"
        return None

    def answer(self, edit=False):
        second = self.changed if edit and self.changed else self.second
        return (self.first, second)


def language(pieces, a, b, edit, cancel, zh):
    p, q, d, n = a
    i, _, turn, k = b

    def item(j):
        code = pieces[j].color
        return ZH[code] + "色物体" if zh else "the " + code + " piece"

    if zh:
        initial = (
            f"先把{item(p)}往{DIR[d][1]}移动{n}厘米"
            if p == q
            else f"先把{item(p)}摆在{item(q)}正{DIR[d][1]}方{n}厘米处"
        )
        text = (
            initial
            + f"。然后将{item(i)}放到刚搬过的物体正{DIR[turn][1]}方{k}厘米处，按它的最新位置对齐。"
        )
        if cancel:
            return text, "暂停，保持夹紧，不要放下。"
        if edit:
            return (
                text,
                f"第二步改一下，把它放到参照物正{DIR[edit[2]][1]}方{edit[3]}厘米处。",
            )
    else:
        initial = (
            f"First move {item(p)} {n} cm {DIR[d][0]}"
            if p == q
            else f"First put {item(p)} {n} cm {REL[d]} {item(q)}"
        )
        text = (
            initial
            + f". Then place {item(i)} {k} cm {REL[turn]} the one you just moved, using its latest position."
        )
        if cancel:
            return text, "Pause now. Keep holding it, do not release it."
        if edit:
            return (
                text,
                f"Change step two. Put it {edit[3]} cm {REL[edit[2]]} the reference instead.",
            )
    return text, ""


def generate(split):
    seed, n = BATCHES[split]
    rng = random.Random(seed)
    result = []
    for rep in range(n):
        for j, task in enumerate(TASKS):
            d = list(AXES)[(rep + j) % 4]
            fwd = AXES[d]
            tangent = (fwd[1], -fwd[0])
            choices = (
                ["red", "blue", "yellow", "green", "purple"]
                if split != "transfer"
                else ["pink", "cyan", "orange", "purple", "green"]
            )
            colors = rng.sample(choices, 3)
            pieces = []
            order = list(range(3))
            rng.shuffle(order)
            for i, col in enumerate(colors):
                lateral = (order[i] - 1) * 0.155 + rng.uniform(-0.005, 0.005)
                depth = rng.uniform(-0.089, -0.078)
                xy = tuple(t * lateral + v * depth for t, v in zip(tangent, fwd))
                kinds = (
                    ("box", "cylinder")
                    if split != "transfer"
                    else ("octagon", "box", "cylinder")
                )
                kind = kinds[(rep + j + i) % len(kinds)]
                a = rng.uniform(0.0185, 0.022)
                b = a if kind == "cylinder" else a + rng.uniform(0.006, 0.009)
                width = (a, b, rng.uniform(0.020, 0.025))
                pieces.append(Item(col, xy, width, rng.uniform(-0.42, 0.42), kind))
            p, i = rng.sample(range(3), 2)
            q = (
                p
                if (rep // 2 + j + rep) % 2 == 0
                else next(k for k in range(3) if k not in (p, i))
            )
            sign = 1 if order[q] == 0 else -1 if order[q] == 2 else rng.choice((-1, 1))

            def lateral_direction(side):
                return next(
                    k for k, v in AXES.items() if v == tuple(side * z for z in tangent)
                )

            first = (p, q, d, rng.choice((15, 16, 17, 18)))
            second = (i, p, lateral_direction(sign), rng.choice((13, 14, 16, 17)))
            change = ()
            if task in ("edit", "both"):
                flip = -sign if order[q] == 1 else sign
                change = (i, p, lateral_direction(flip), 18 if second[3] <= 14 else 12)
            language_zh = (rep + int(j / 2)) % 2 == 1
            text, edit = language(
                pieces, first, second, change, task == "pause", language_zh
            )
            magnitude = rng.uniform(0.77, 0.85)
            force = tuple(magnitude * v for v in fwd)
            anchor = shift(pieces[q].xy, d, first[-1])
            for action in (second, change):
                if not action:
                    continue
                end = shift(anchor, *action[2:])
                assert abs(end[0]) < 0.25 and abs(end[1]) < 0.20
                assert all(dist(end, part.xy) > 0.106 for part in pieces)
            result.append(
                Scenario(
                    Layout(tuple(pieces), ()),
                    task,
                    text,
                    edit,
                    first,
                    second,
                    change,
                    force,
                    len(result),
                    split,
                )
            )
    return result
