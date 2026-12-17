"""Freeze both predeclared simulation panels before evaluating any new layout."""

import argparse
from datetime import datetime, timezone
import importlib.metadata as packages
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts/rua_stream"), str(ROOT / "scripts/rua_transfer")]

from trial import (  # noqa: E402
    HORIZON,
    HZ,
    MAX_AGE_MS,
    MAX_REQUESTS,
    SEEDS,
    START,
    sources,
    suite,
)
from serve_models import PROFILES, spec  # noqa: E402
from verify_rua_stream import digest  # noqa: E402

ARMS = {
    "live": ({}, ()),
    "last": ({"memory": "last"}, ("history",)),
    "pair": ({"memory": "pair"}, ("history",)),
    "turn": ({"delivery": "turn"}, ("redirect", "displace", "cancel", "stop", "carry")),
    "paused": ({"paused": True}, ("static", "inflight", "displace")),
    "json": ({"syntax": "json"}, ()),
}


def generate():
    sources_now = sources()
    common = dict(
        sources=sources_now,
        packages={
            p: packages.version(p)
            for p in ("numpy", "mujoco", "opencv-python", "Pillow")
        },
        hz=HZ,
        operator="asynchronous",
        preface="synchronized",
        held_tool=True,
        max_age_ms=MAX_AGE_MS,
        requests=MAX_REQUESTS,
        horizon=HORIZON,
        start=START,
    )
    rows = {}
    for split in ("reserve", "extension"):
        cases = [x.describe() for x in suite(split)]
        for profile in PROFILES:
            for key, (overrides, kinds) in ARMS.items():
                config = dict(
                    profile=profile,
                    memory="delta",
                    syntax="brief",
                    delivery="live",
                    paused=False,
                )
                config.update(overrides)
                version = {**common, "config": config, "server": spec(profile)}
                items = [c for c in cases if not kinds or c["family"] in kinds]
                rows[f"{key}-{split}-{profile}-v3"] = dict(
                    split=split,
                    seed=SEEDS[split],
                    development=f"{key}-dev-{profile}-v3",
                    n=len(items),
                    families=kinds,
                    config=config,
                    cases=digest(items),
                    version=digest(version),
                )
    return dict(
        schema="rua-stream-3",
        design="All cases once per condition. Do not tune between panels. Report unsuccessful episodes and interrupted runs separately. Reserve is primary. Extension changes the palette and tray colors.",
        units="Paired layouts and operator interventions. Several cases share one layout. Do not treat them as independent physical trials.",
        primary="End state, action sequence, non-target motion over 12 mm, wrong tray and false confirmation. Require delivered event on event tasks. No release on negative tasks.",
        timing="Wall time per model response, first token, RGB-D capture to dispatch, event arrival to cancellation and accepted replacement, trajectory and residual motion, ticks over 50 ms. Report paused inference waits separately.",
        contrasts={
            "memory": "last vs pair vs live on identical-endpoint motion cues",
            "delivery": "turn vs live on shared operator updates and physical displacement, identical emergency stop",
            "clock": "paused vs live on static, in-flight replacement and displacement",
            "format": "json vs live with matching images, model and hardware",
            "stack": "4b vs 27b within each condition, including projector and tokenizer differences",
        },
        common=common,
        models={p: spec(p) for p in PROFILES},
        registered=rows,
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("output", type=Path)
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    planned = generate()
    if args.check:
        locked = json.loads(args.output.read_bytes())
        locked.pop("when")
        if json.loads(json.dumps(planned)) != locked:
            raise ValueError("The reserved panel, model or implementation changed")
    else:
        with args.output.open("x", encoding="utf8") as f:
            json.dump(
                {"when": datetime.now(timezone.utc).isoformat(), **planned}, f, indent=2
            )
            f.write("\n")
    print(
        len(planned["registered"]),
        "conditions",
        sum(r["n"] for r in planned["registered"].values()),
        "simulated episodes",
    )


if __name__ == "__main__":
    main()
