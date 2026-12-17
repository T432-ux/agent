"""Run a two-factor speech and perception study under the same onset hold."""

import argparse
from datetime import datetime, timezone
from functools import partial
from hashlib import sha256
from pathlib import Path
import random
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parent / "rua_voice")]
import duplex as live  # noqa: E402
import interaction  # noqa: E402
from rua_listen import domain  # noqa: E402
import runtime  # noqa: E402

SPLITS = ("dev", "new", "rephrase")


def rephrase():
    """Different positions, requests, wording and rates. Reuse four voices explicitly."""
    from dataclasses import asdict
    from scenes import FAMILIES, COLORS
    from world import Item, Layout

    rng = random.Random(495704)
    colors = COLORS | {"orange": "橙色"}
    for j, speed in enumerate((0.94, 1.05, 0.98, 1.13)):
        inks = rng.sample(["red", "blue", "green"], 3)
        trays = rng.sample(["purple", "orange", "yellow"], 2)

        def item(c, x, y):
            return Item(
                c, (x + rng.uniform(-0.012, 0.012), y + rng.uniform(-0.012, 0.012))
            )

        layout = Layout(
            tuple(item(c, x, -0.064) for x, c in zip((-0.185, 0, 0.185), inks)),
            tuple(item(c, x, 0.159) for x, c in zip((-0.16, 0.16), trays)),
        )
        a, b = rng.sample(range(3), 2)
        z = rng.randrange(2)
        initial = f"请把{colors[inks[a]]}方块放进{colors[trays[z]]}托盘。"
        for family in FAMILIES:
            source, destination = a, z
            instruction = ""
            if family == "switch":
                source = b
                instruction = f"托盘不动，换成{colors[inks[b]]}的方块。"
            elif family == "tray":
                destination = 1 - z
                instruction = f"换到{colors[trays[destination]]}托盘里面。"
            elif family in ("cancel", "hold"):
                instruction = "停下，先别动。"
            yield dict(
                name=f"rephrase-{j}-{family}",
                family=family,
                layout=asdict(layout),
                voice=j,
                speed=speed,
                first=initial,
                follow=instruction,
                pick=source,
                tray=destination,
                trigger="carry" if family in ("tray", "hold") else "approach",
            )


def sources():
    return live.sources() | {
        str(p.relative_to(live.ROOT)): sha256(p.read_bytes()).hexdigest()
        for p in sorted(HERE.glob("*.py"))
    }


def manifest(split, profile, variant, synth):
    if split not in SPLITS or variant not in domain.MODES:
        raise ValueError("Invalid preparation")
    m = live.manifest("dev" if split == "rephrase" else split, profile, "barge", synth)
    if split == "rephrase":
        m.update(split=split, cases=list(rephrase()))
        for c in m["cases"]:
            c["clips"] = [
                live.digest(synth(c[k], c["voice"], c["speed"]))
                for k in ("first", "follow")
                if c[k]
            ]
    m["version"].update(
        variant=variant,
        sources=sources(),
        bias=domain.BIAS if variant in ("lexicon", "both") else 0,
        buttons=variant in ("buttons", "both"),
    )
    return m


def run(a, synth):
    if (
        not a.profile
        or not a.server
        or live.verify(a.profile, a.server) != live.spec(a.profile)
    ):
        raise ValueError("Check deployed profile")
    reg = live.read(a.protocol)["groups"] if a.protocol else {}
    for variant in a.variant:
        name = f"{a.profile}-{variant}-{a.split}"
        folder = a.out / name
        m = manifest(a.split, a.profile, variant, synth)
        if a.split != "dev" and reg.get(name) != live.hash_data(m):
            raise ValueError("Missing or changed registration")
        v = m["version"]
        decoder = domain.recognizer(a.models, variant)
        # The original paced scene takes a single module-level controller factory.
        # Only its inference callback changes, in this single-experiment process.
        interaction.Controller = (
            partial(runtime.Controller, infer=domain.with_buttons)
            if v["buttons"]
            else runtime.Controller
        )
        try:
            first = live.rua_runs.begin(folder, m, a.resume and folder.exists())
            for i, c in enumerate(m["cases"][first:], first):
                if sources() != v["sources"]:
                    raise ValueError("Source changed")
                d = folder / f"{i:03}"
                d.mkdir()
                r = live.play(c, a.profile, "barge", decoder, synth)
                live.rua_runs.store(d / "record.json", r)
                print(
                    name,
                    i,
                    c["name"],
                    r["status"],
                    len(r["ticks"]),
                    [x["text"] for x in r["delivered"] if x["kind"] == "final"],
                    [q["text"] for q in r["requests"]],
                    flush=True,
                )
            if sources() != v["sources"]:
                raise ValueError("Source changed")
        finally:
            interaction.Controller = runtime.Controller


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--models", type=Path, required=True)
    ap.add_argument("--split", choices=SPLITS, required=True)
    ap.add_argument("--register", nargs="+", choices=live.PROFILES)
    ap.add_argument("--server", type=Path)
    ap.add_argument("--profile", choices=live.PROFILES)
    ap.add_argument("--protocol", type=Path)
    ap.add_argument("--variant", choices=domain.MODES, nargs="+", default=domain.MODES)
    ap.add_argument("--resume", action="store_true")
    a = ap.parse_args()
    live.cv2.setNumThreads(1)
    synth = live.renderer(a.models)
    if not a.register:
        return run(a, synth)
    if a.split == "dev":
        raise ValueError("Development has no registry")
    groups = {
        f"{p}-{variant}-{a.split}": live.hash_data(manifest(a.split, p, variant, synth))
        for p in a.register
        for variant in a.variant
    }
    live.rua_runs.store(
        a.out,
        dict(
            when=datetime.now(timezone.utc).isoformat(),
            groups=groups,
            goal="Same 20 ms digital input, early hold, model and 20 Hz physics. Two factors: vocabulary boost and measured button descriptions. Score observed successful physical completions, false completion, changes, early and loaded stop, superseded commands and timing. Keep older layouts separate from new phrases.",
        ),
    )
    print(len(groups), live.hash_data(live.read(a.out)))


if __name__ == "__main__":
    main()
