"""New spoken-style text revisions at different offsets from exposure. Simulation only."""

import argparse
from dataclasses import replace
from datetime import datetime, timezone
from hashlib import sha256
import importlib.metadata as packages
import json
from pathlib import Path
import random
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [
    str(ROOT / p)
    for p in ("src", "scripts", "scripts/rua_stream", "scripts/rua_transfer")
]

import rua_runs  # noqa: E402
from cases import Scenario, suite  # noqa: E402
from router import Router, POLICIES  # noqa: E402
from trial import play, write, sources, HZ, HORIZON, START, MAX_REQUESTS, MAX_AGE_MS  # noqa: E402
from serve_models import spec, verify  # noqa: E402

SEEDS = {"dev": 1763, "new": 2677}


def cases(split):
    rng = random.Random(SEEDS[split])
    initial = [
        x
        for x in suite("development" if split == "dev" else "reserve")
        if x.family == "static"
    ]
    for i, base in enumerate(initial):

        def jitter(p):
            return replace(p, xy=tuple(x + rng.uniform(-0.009, 0.009) for x in p.xy))

        layout = replace(
            base.layout,
            pieces=tuple(jitter(p) for p in base.layout.pieces),
            trays=tuple(jitter(p) for p in base.layout.trays),
        )
        first, other = rng.sample(range(3), 2)
        tray = rng.randrange(2)
        old, new = [layout.trays[j].color for j in (tray, 1 - tray)]
        now = layout.pieces[other].color
        request = f"Put the piece that just moved in the {old} tray."
        keep = f"Keep the same piece that moved before my first request. Use the {new} tray instead."
        # All variants start from the same moving cue. Vary timing only
        # at the input source. Never send this schedule to the policy.
        for tag, pick, dest, text, ticks in (
            (
                "change",
                other,
                tray,
                f"Actually take the {now} piece instead. Keep the original tray.",
                1,
            ),
            ("keep", first, 1 - tray, keep, 1),
            ("late", first, 1 - tray, keep, 15),
            ("cancel", None, None, "Cancel my request. Leave all the pieces alone.", 1),
        ):
            yield Scenario(
                f"{split}-{i}-{tag}",
                layout,
                request,
                "inflight",
                pick,
                dest,
                update=text,
                cue=first,
                delay_ticks=ticks,
                lead_ms=(21, 15, 9, 13)[i],
            )


def digest(data):
    return sha256(
        json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def manifest(split, policy):
    initial, after, overlap, retain = POLICIES[policy]
    cfg = dict(
        profile=initial,
        correction=after,
        parallel=overlap,
        anchor=retain,
        routing=policy,
        syntax="brief",
        memory="delta",
        paused=False,
    )
    version = dict(
        config=cfg,
        server=spec(initial),
        both={p: spec(p) for p in ("4b", "27b")},
        start=START,
        max_age_ms=MAX_AGE_MS,
        requests=MAX_REQUESTS,
        hz=HZ,
        horizon=HORIZON,
        held_tool=True,
        preface="move",
        packages={
            k: packages.version(k)
            for k in ("Pillow", "mujoco", "opencv-python", "numpy")
        },
        sources={
            **sources(),
            **rua_runs.source(),
            **{
                str(p.relative_to(ROOT)): sha256(p.read_bytes()).hexdigest()
                for p in HERE.glob("*.py")
            },
        },
    )
    return dict(
        split=split,
        seed=SEEDS[split],
        version=version,
        cases=[c.describe() for c in cases(split)],
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--register", action="store_true")
    ap.add_argument("--policy", choices=POLICIES)
    ap.add_argument("--split", choices=SEEDS, default="dev")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--small", type=Path)
    ap.add_argument("--large", type=Path)
    ap.add_argument("--prior", type=Path)
    ap.add_argument("--lock", type=Path)
    a = ap.parse_args()
    if a.register:
        write(
            a.out,
            dict(
                registered=datetime.now(timezone.utc).isoformat(),
                arms={
                    name: dict(
                        digest=digest(manifest("new", name)),
                        n=len(manifest("new", name)["cases"]),
                    )
                    for name in POLICIES
                },
                design="Same 4B and 27B simultaneously resident for all arms. Measure time to new dispatch and erroneous motion, conditioned on physical success and all cases separately. Different source, retained moving source with new tray early or late, cancellation. Count all responses including retired calls.",
            ),
        )
        return
    if not (a.small and a.large and a.policy):
        ap.error("Provide both server descriptions and a policy")
    m = manifest(a.split, a.policy)
    if a.split == "new":
        if not (a.lock and a.prior):
            ap.error("Expected a protocol and a frozen development run")
        dev = json.loads((a.prior / "manifest.json").read_bytes())
        registered = json.loads(a.lock.read_bytes())["arms"]
        if not (
            dev["split"] == "dev"
            and dev["version"] == m["version"]
            and registered[a.policy]["digest"] == digest(m)
            and all(
                (a.prior / f"{i:03}" / "record.json").exists()
                for i in range(len(dev["cases"]))
            )
        ):
            raise ValueError("Changed setup")
    for key, p in (("4b", a.small), ("27b", a.large)):
        assert verify(key, p) == m["version"]["both"][key]
    start = rua_runs.begin(a.out, m, a.resume)
    for i, c in enumerate(cases(a.split)):
        if i < start:
            continue
        folder = a.out / f"{i:03}"
        folder.mkdir()
        r = play(c, Router(c.instruction, a.policy), folder)
        print(
            i,
            c.name,
            r["status"],
            [(q["profile"], q["pair"]) for q in r["requests"]],
            flush=True,
        )
    assert m == manifest(a.split, a.policy)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Use the standard interpreter")
    main()
