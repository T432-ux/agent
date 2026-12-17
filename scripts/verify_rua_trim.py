"""Recompute the signed post-contact error from original RGB measurements only."""

from argparse import ArgumentParser
from hashlib import sha256
import json
import lzma
from math import cos, sin, isfinite
from statistics import median

from verify_rua_dojo import REPORT, read
from rua_runs import store

GROUPS = {
    "glide": {"steer-first-27b": 6, "sight-first-27b": 6},
    "panel": {"panel-turn-27b": 2},
}
RESULT = REPORT / "glide/brake/observed.json"


def samples(rows):
    events = [
        e for r in rows for e in r["events"] if e["event"] in ("measure", "propose")
    ]
    for i, proposal in enumerate(events):
        if proposal["event"] != "propose" or "trim" not in proposal:
            continue
        if (
            not 0 < i < len(events) - 1
            or events[i - 1]["event"] != "measure"
            or events[i + 1]["event"] != "measure"
        ):
            raise ValueError("Trim missing an adjacent observation")
        following = events[i + 1]
        if not events[i - 1]["tick"] <= proposal["tick"] < following["tick"]:
            raise ValueError("Invalid timing")
        # gap = target - observed, residual = predicted - target.
        # Measuring each AGAINST the pad suppresses any absolute camera drift.
        x, y = [
            -1000 * (a + b)
            for a, b in zip(following["gap"], proposal["residual"][:2], strict=True)
        ]
        yaw = proposal["path"][-1][2]
        if not all(map(isfinite, (x, y, yaw))):
            raise ValueError("Missing pose")
        yield dict(
            start=proposal["tick"],
            end=following["tick"],
            along=round(x * cos(yaw) + y * sin(yaw), 6),
            across=round(y * cos(yaw) - x * sin(yaw), 6),
        )


def observed():
    out = {}
    for source, names in GROUPS.items():
        p = REPORT / source
        file = p / "episodes.jsonl.xz"
        lock = read(p / "study.json")
        if sha256(file.read_bytes()).hexdigest() != lock["sha256"]:
            raise ValueError("Different archive")
        with lzma.open(file, "rb") as f:
            for key in lock["groups"]:
                row = f.readline()
                if key not in names:
                    continue
                name, _, _, episodes, *_ = json.loads(row)
                if name != key or len(episodes) != names[key] or name in out:
                    raise ValueError("Wrong episode set")
                out[key] = [list(samples(rows)) for rows in episodes]
    if set(out) != set().union(*GROUPS.values()):
        raise ValueError("Incomplete groups")
    mm = [
        event["along"]
        for group in out.values()
        for episode in group
        for event in episode
    ]
    return dict(
        episodes=out,
        n=len(mm),
        ahead=sum(x > 0 for x in mm),
        minimum=min(mm),
        middle=median(mm),
        maximum=max(mm),
    )


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    args = p.parse_args()
    result = observed()
    if args.write:
        store(RESULT, result)
    if result != read(RESULT):
        raise ValueError("Measurements changed")
    print({k: v for k, v in result.items() if k != "episodes"})


if __name__ == "__main__":
    main()
