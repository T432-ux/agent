"""Private stimuli where the user's words precede the deciding physical signal."""

from dataclasses import asdict, dataclass
import math
import random

from world import Layout, Item
from rua_relative.cases import AXES, Scenario, language, shift


PARTS = {"pilot": (842609, 2), "test": (843101, 12), "transfer": (844861, 8)}


@dataclass(frozen=True)
class Instance:
    scenario: Scenario
    group: int
    delay: int
    command: str
    condition: str

    def dump(self):
        return asdict(self)


def words(zh, opposite, distance):
    if zh:
        direction = "滑动方向的反方向" if opposite else "滑动的同一方向"
        return f"改一下，等参照物下一次滑动停下。把手里的这件放在它的新位置沿{direction} {distance} 厘米处。"
    way = (
        "in the direction opposite to its slide"
        if opposite
        else "in the same direction as its slide"
    )
    return f"Change of plan. Wait for the reference to finish its next slide. Place the held object {distance} cm from its new centre, {way}."


def generate(part):
    seed, n = PARTS[part]
    rng = random.Random(seed)
    cases = []
    for g in range(n):
        front = list(AXES)[g % 4]
        forward = AXES[front]
        side = (-forward[1], forward[0])
        zh = (g // 2 + g) % 2 == 1
        opposite = (g // 2) % 2 == 1 if part != "pilot" else bool(g)
        colors = (
            ["yellow", "purple", "red", "green", "blue"]
            if part != "transfer"
            else ["orange", "purple", "pink", "green", "cyan"]
        )
        pieces = []
        for i, color in enumerate(rng.sample(colors, 3)):
            depth = rng.uniform(-0.086, -0.077)
            lateral = (i - 1) * 0.156 + rng.uniform(-0.002, 0.002)
            xy = tuple(depth * a + lateral * b for a, b in zip(forward, side))
            a = rng.uniform(0.0188, 0.0213)
            shape = (
                ("box", "cylinder", "octagon")
                if part == "transfer"
                else ("box", "cylinder")
            )
            form = shape[(i + g) % len(shape)]
            size = (
                a,
                a if form == "cylinder" else a + 0.007,
                rng.uniform(0.021, 0.024),
            )
            pieces.append(Item(color, xy, size, rng.uniform(-0.37, 0.37), form))
        items = list(enumerate(pieces))
        rng.shuffle(items)
        ids = {index: k for k, (index, _) in enumerate(items)}
        layout = Layout(tuple(q for _, q in items), ())
        # After the first placement the reference is near the centreline.
        # There is room on either side for the *same* follow-up sentence.
        movable = rng.choice((0, 2))
        pick = ids[movable]
        subject = ids[1] if g % 3 else ids[2 - movable]
        first = (subject, ids[1], front, rng.choice((15, 16, 17)))

        def along(d):
            return next(k for k, v in AXES.items() if v == tuple(d * y for y in side))

        second = (pick, subject, along(rng.choice((-1, 1))), rng.choice((12, 13, 17)))
        distance = rng.choice((14, 15, 16))
        edit = words(zh, opposite, distance)
        text, _ = language(layout.pieces, first, second, (), False, zh)
        delay = rng.choice((4, 7, 11, 14))
        amplitude = rng.uniform(0.78, 0.84)
        branches = [("slide", 1), ("slide", -1)]
        if g % 2 == 0:
            branches.append(("quiet", 1))
        else:
            branches.append(("stop", -1))
        rng.shuffle(branches)
        for kind, sign in branches:
            moved = along(sign)
            change = (pick, subject, along(-sign if opposite else sign), distance)
            ref0 = shift(layout.pieces[first[1]].xy, front, first[3])
            ref1 = shift(ref0, moved, 4)
            final = shift(ref1, *change[2:])
            assert abs(final[0]) < 0.23 and abs(final[1]) < 0.209
            assert math.dist(final, layout.pieces[pick].xy) > 0.123
            force = tuple(float(v * amplitude) for v in AXES[moved])
            sample = Scenario(
                layout,
                "both",
                text,
                edit,
                first,
                second,
                change,
                force,
                len(cases),
                part,
            )
            cases.append(
                Instance(sample, g, delay, "opposite" if opposite else "same", kind)
            )
    return cases
