"""Run the bounded practice skill on every advertised seed, layout and colour pair.

The requested piece and tray are given, as in the UI snippet. This does not
measure model capabilities, human performance, or a RoboDojo success rate.
No wall-clock delay, command queue, browser or live frame streaming in this test.
"""

from __future__ import annotations

import argparse
import csv
import time
from collections import Counter
from pathlib import Path

import numpy as np
from practice import HOME, TASKS, Skill, World, choose, limit, measure, scene, verdict


def run(name, seed, layout):
    spec = TASKS[name]
    with World(scene(seed, layout)) as world:
        error = ""
        try:
            obs = measure(world.clock, time.monotonic_ns(), world.view())
            source = choose(obs, spec["pick"], "piece")
            dest = choose(obs, spec["tray"], "tray")
            command = np.array(HOME)
            skill = Skill(obs, source, dest, command)
            while not skill.finished:
                command = limit(command, skill.advance(world.read()))
                world.step(command)
                if world.clock >= spec["steps"]:
                    raise ValueError("Step limit")
        except (ValueError, RuntimeError) as exc:
            error = f"{type(exc).__name__}: {exc}"
        return dict(
            task=name, seed=seed, layout=layout, **verdict(world, spec), error=error
        )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("out", type=Path, help="New CSV")
    args = cli.parse_args()
    failed = Counter()
    n = 0
    with args.out.open("x", newline="", encoding="utf8") as stream:
        for seed in range(3):
            for layout in range(50):
                for name in TASKS:
                    row = run(name, seed, layout)
                    if n == 0:
                        writer = csv.DictWriter(
                            stream, fieldnames=list(row), lineterminator="\n"
                        )
                        writer.writeheader()
                    writer.writerow(row)
                    n += 1
                    if row["error"] or not row["success"]:
                        failed[row["error"] or "Did not pass"] += 1
            stream.flush()
            print(f"Processed {n} practices, {failed.total()} failures", flush=True)
    if failed:
        raise SystemExit(str(failed))


if __name__ == "__main__":
    main()
