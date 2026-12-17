"""A shared request branches into possible edits. Only the experimenter reads this file."""

from dataclasses import replace
import random

from cases import Scenario, suite

SEEDS = {"dev": 9811, "new": 12419, "shift": 361993}
CN = dict(
    red="红色",
    orange="橙色",
    yellow="黄色",
    green="绿色",
    cyan="青色",
    blue="蓝色",
    purple="紫色",
    pink="粉色",
)


def cases(split):
    if split == "dev":
        # Keep both known failures from the first palette transfer and
        # counterexamples with a real edit to the receiving tray.
        for c in suite("extension"):
            if (
                c.name.startswith("extension-0-")
                and c.family in {"static", "inflight", "carry", "displace", "redirect"}
            ) or c.name == "extension-3-absent":
                yield c
        return
    rng = random.Random(SEEDS[split])
    bases = [c.layout for c in suite("reserve") if c.family == "static"]
    contrasts = [("orange", "yellow"), ("pink", "purple"), ("blue", "cyan")]
    rng.shuffle(contrasts)
    for i in range(6):
        # Pair nearest-hue receivers. One source shares a receiver color.
        receivers = list(contrasts[i // 2])
        rng.shuffle(receivers)
        cs = rng.sample([c for c in CN if c not in receivers], 3)
        missing = cs.pop()
        cs.append(rng.choice(receivers))
        rng.shuffle(cs)
        base = bases[i % len(bases)]
        pieces = tuple(
            replace(
                p,
                color=c,
                xy=(x + rng.uniform(-0.018, 0.018), rng.uniform(-0.091, -0.061)),
                yaw=rng.uniform(-0.33, 0.33) if p.shape == "box" else 0.0,
            )
            for c, p, x in zip(cs, base.pieces, (-0.191, 0, 0.191), strict=True)
        )
        trays = tuple(
            replace(
                t,
                color=c,
                xy=(x + rng.uniform(-0.009, 0.009), rng.uniform(0.145, 0.166)),
            )
            for c, t, x in zip(receivers, base.trays, (-0.154, 0.154), strict=True)
        )
        layout = replace(base, pieces=pieces, trays=trays)
        a, b = rng.sample(range(3), 2)
        dest = rng.randrange(2)
        x, y = pieces[a].xy
        shift = x + rng.uniform(-0.013, 0.013), y + rng.uniform(0.096, 0.104)
        chinese = bool(i % 2)

        def phrase(src, receiver):
            if chinese:
                return f"把{CN[cs[src]]}物块放进{CN[receivers[receiver]]}托盘。"
            return f"Place the {cs[src]} block in the {receivers[receiver]} tray."

        def source(color):
            return (
                f"改拿{CN[color]}物块，目的地不变。"
                if chinese
                else f"Correction, take the {color} piece instead. Same destination."
            )

        def destination(color):
            return (
                f"目标物块不变，改用{CN[color]}托盘。"
                if chinese
                else f"Keep the same piece. Use the {color} tray instead."
            )

        latest = destination(receivers[1 - dest])
        absent = source(missing) + (
            "找不到就停下。" if chinese else " If missing, do nothing."
        )
        for tag, family, pick, tray, update in (
            ("stationary", "static", a, dest, ""),
            ("source", "inflight", b, dest, source(cs[b])),
            ("receiver", "inflight", a, 1 - dest, latest),
            ("both", "inflight", b, 1 - dest, phrase(b, 1 - dest)),
            ("unavailable", "inflight", None, None, absent),
            ("drift", "displace", a, dest, ""),
            ("holding", "carry", a, 1 - dest, latest),
        ):
            yield Scenario(
                f"{split}-{i}-{tag}",
                layout,
                phrase(a, dest),
                family,
                pick,
                tray,
                update=update,
                delay_ticks=1 if family == "inflight" else 3 + i % 3,
                lead_ms=(9, 17, 23)[i % 3],
                shift=shift if family == "displace" else None,
            )
