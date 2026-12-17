"""Pre-register stimulus schedules and private scoring criteria. Never import from the policy."""

from dataclasses import asdict, dataclass
import random

from world import Item, Layout

SEEDS = {"pilot": 509012, "development": 509027, "reserve": 509066, "extension": 509089}
KINDS = (
    "static",
    "history",
    "redirect",
    "carry",
    "inflight",
    "cancel",
    "stop",
    "displace",
    "absent",
)


@dataclass(frozen=True)
class Scenario:
    name: str
    layout: Layout
    instruction: str
    family: str
    pick: int | None
    tray: int | None
    update: str = ""
    cue: int | None = None
    shift: tuple | None = None
    delay_ticks: int = 3
    lead_ms: int = 0
    canonical: bool = False

    def describe(self):
        return asdict(self)


def suite(split):
    rng = random.Random(SEEDS[split])
    count = {"pilot": 1, "development": 2, "reserve": 4, "extension": 4}[split]
    cases = []
    for i in range(count):
        # Layouts and initial language are shared across possible futures.
        colors = ["red", "blue", "green", "orange", "yellow"]
        receivers = ["purple", "cyan"]
        if split == "extension":
            colors = ["red", "green", "pink", "blue", "purple"]
            receivers = ["orange", "yellow"]
        rng.shuffle(colors)
        rng.shuffle(receivers)
        pieces = []
        for j, x in enumerate((-0.202, 0.0, 0.202)):
            x += rng.uniform(-0.022, 0.022)
            y = rng.uniform(-0.086, -0.048)
            size = rng.choice((0.020, 0.022, 0.024))
            cylinder = rng.choice((True, False)) if split != "pilot" else False
            half = (
                size,
                size if cylinder else size + 0.005,
                rng.choice((0.021, 0.024, 0.026)),
            )
            yaw = 0.0 if cylinder else rng.uniform(-0.38, 0.38)
            pieces.append(
                Item(colors[j], (x, y), half, yaw, "cylinder" if cylinder else "box")
            )
        trays = tuple(
            Item(
                c, (x + rng.uniform(-0.011, 0.011), 0.158 + rng.uniform(-0.006, 0.006))
            )
            for c, x in zip(receivers, (-0.16, 0.16))
        )
        layout = Layout(tuple(pieces), trays)
        first, second = rng.sample(range(3), 2)
        dest = rng.randrange(2)
        prompt = f"Put the {colors[first]} piece into the {receivers[dest]} tray."
        prefix = f"{split}-{i}"

        def row(family, source=first, target=dest, text=prompt, tag="", **kw):
            cases.append(
                Scenario(
                    prefix + "-" + family + tag,
                    layout,
                    text,
                    family,
                    source,
                    target,
                    lead_ms=(8, 19, 31, 42)[i % 4] if family != "inflight" else 14,
                    canonical=family == "history",
                    **kw,
                )
            )

        row("static")
        question = f"Put the piece that moved into the {receivers[dest]} tray. Leave the others alone."
        for suffix, who in zip(("a", "b"), (first, second)):
            row("history", who, text=question, tag=suffix, cue=who)
        edit = f"Change that. Take the {colors[second]} piece instead. Keep the destination."
        row("redirect", second, update=edit, delay_ticks=3 + i % 3)
        row("inflight", second, update=edit, delay_ticks=1)
        row(
            "carry",
            first,
            1 - dest,
            update=(
                f"Keep holding that piece. Change the destination to the {receivers[1 - dest]} tray."
            ),
        )
        row(
            "cancel",
            None,
            None,
            update="I changed my mind. Leave every piece where it is. Do not pick anything up.",
        )
        row("stop", None, None)
        old = pieces[first].xy
        row("displace", shift=(old[0] + rng.uniform(-0.014, 0.014), old[1] + 0.102))
        row(
            "absent",
            None,
            None,
            text=f"Put the {colors[3]} piece into the {receivers[dest]} tray. If not present, do nothing.",
        )
    return cases
