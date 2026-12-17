"""Report RoboDojo coverage by task, seed and variant. Never average different runs."""

import argparse
from hashlib import sha256
import json
import lzma
from pathlib import Path
import re

import verify_rua_dojo as base
from rua_runs import store
from rua_dojo.catalog import CONTROL, roster

if not __debug__:
    raise RuntimeError("Run with assertions")

# Exclude preliminary controls, repeated development, stressors and language-only queries.
PRIMARY = re.compile(
    r"ordered27-a-joined|ordered4-local|base4-one|feedback4-one-v2|base27-(?:one|two)-c18(?:-joined)?|feedback27-(?:one|two)-c18-v2(?:-joined)?|(?:align|cover|push|bottles|tower|free|lift|bowls)27-local-c18|range-[0-9]{2}-27b|range-(?:13|23)-27b-peer"
)


def schedule(catalog, bench=None):
    rules = catalog["rules"]
    assert catalog["benchmark"] == base.PINS["."] and catalog["release"] == base.REV
    if bench:
        src = (bench / CONTROL).read_bytes()
        assert sha256(src).hexdigest() == catalog["schedule"]
        assert rules == roster(src.decode())
    slots = {}
    dimensions = rules["DIMENSIONS"]
    assert rules["EXPECTED_SEEDS"] == [0, 1, 2]
    assert (rules["PAIRED_HALF_EPISODES"], rules["STANDALONE_EPISODES"]) == (25, 50)
    assert len(dimensions) == 5 and len(dimensions["Generalization"]) == 12
    for category, tasks in dimensions.items():
        for task in tasks:
            assert task not in slots and catalog["tasks"][task]["dimension"] == category
            slots[task] = (
                {"base": 25, "random": 25}
                if category == "Generalization"
                else {"base": 50}
            )
    assert len(slots) == 42 and slots.keys() == catalog["tasks"].keys()
    return slots


def account(runs, limits, seeds):
    """Raw episode counts and positions in a potential evaluation have different units."""
    cells = {}
    first = {}
    unaligned = {}
    extras = 0
    for name, v in runs.items():
        t = v["task"]
        main = t.removesuffix("_random")
        part = "base" if t == main else "random"
        seed = v["seed"]
        if main not in limits or part not in limits[main] or seed not in seeds:
            raise ValueError("Unscheduled cohort")
        key = (main, seed, part)
        if key in cells:
            raise ValueError(
                "Do not splice retests into the same task, seed and variant"
            )
        cap = limits[main][part]
        rows = v["observations"]
        # A native zero before the first image (e.g. an unsupported simulator
        # primitive) is still an official record. It cannot certify that a
        # policy has seen a scene. Never backfill it with a later episode.
        aligned = v.get("aligned", True)
        used = rows[:cap] if aligned else []
        if not aligned:
            unaligned[name] = dict(
                task=t,
                seed=seed,
                part=part,
                positions=min(cap, len(rows)),
                policy_episodes=v["policy_episodes"],
                results=[
                    {
                        k: r[k]
                        for k in ("layout_id", "success", "score", "error")
                        if k in r
                    }
                    for r in rows
                ],
            )
        assert len({x["layout_id"] for x in rows}) == len(rows)
        cells[key] = dict(
            name=name,
            n=len(used),
            target=cap,
            excess=max(0, len(rows) - cap),
            success=sum(x["success"] for x in used),
        )
        if part == "base" and seed == 0 and aligned:
            initial = [x for x in rows if x["layout_id"] == 0]
            if initial:
                first[main] = dict(
                    name=name, success=initial[0]["success"], score=initial[0]["score"]
                )
        extras += max(0, len(rows) - cap)
    by_task = {}
    for t, parts in limits.items():
        per_seed = {}
        for seed in seeds:
            entries = {
                part: cells[(t, seed, part)]
                for part in parts
                if (t, seed, part) in cells
            }
            n = sum(x["n"] for x in entries.values())
            per_seed[str(seed)] = dict(
                parts=entries, count=n, complete=n == sum(parts.values())
            )
        by_task[t] = dict(
            observed=sum(v["count"] for v in per_seed.values()),
            complete_seeds=sum(v["complete"] for v in per_seed.values()),
            seeds=per_seed,
        )
    return dict(
        tasks_touched=sum(v["observed"] > 0 for v in by_task.values()),
        tasks_finished=sum(v["complete_seeds"] == len(seeds) for v in by_task.values()),
        task_seed_pairs_complete=sum(v["complete_seeds"] for v in by_task.values()),
        eligible_positions=sum(v["n"] for v in cells.values()),
        native_positions=sum(len(v["observations"]) for v in runs.values()) - extras,
        unaligned=unaligned,
        beyond_cap=extras,
        total_observations=sum(len(v["observations"]) for v in runs.values()),
        initial_layout=dict(
            n=len(first), native=sum(k["success"] for k in first.values()), tasks=first
        ),
        by_task=by_task,
    )


def verify(folder, catalog, bench=None):
    limits = schedule(catalog, bench)
    seeds = catalog["rules"]["EXPECTED_SEEDS"]
    study = base.read(folder / "study.json")
    expected = base.read(folder / "summary.json")
    assert expected["study"] == base.digest(study)
    file = folder / base.ARCHIVE
    assert sha256(file.read_bytes()).hexdigest() == study["sha256"]
    groups = {}
    omitted = []
    with lzma.open(file, "rt", encoding="utf8") as f:
        for name in study["batches"]:
            k, reg, official, trajectory, *history = json.loads(f.readline())
            assert k == name
            if not PRIMARY.fullmatch(name):
                omitted.append(k)
                continue
            plan = reg["protocol"]
            if k in study["current"]:
                assert plan["sources"] == base.files(plan.get("adapter", "AgentRUA"))
            assert name.endswith("-joined") == bool(history)
            if history:
                assert len(history) == 1 and history[0]["parts"][0] + "-joined" == name
                base.check_resume(history[0], plan, official, trajectory)
            result = base.grade(plan, official, trajectory)
            stored = expected["runs"][name]
            assert all(stored[a] == b for a, b in result.items())
            assert stored["registration"] == base.digest(reg)
            task, seed = plan["task"], plan["seed"]
            if seed == 0 and task in limits:
                assert plan["layouts"][0] == catalog["tasks"][task]["layout"]
            adapter = plan.get("adapter", "AgentRUA")
            family = plan["profile"] + "-" + adapter
            rows = base.check_result(official)
            groups.setdefault(family, {})[k] = dict(
                task=task,
                seed=seed,
                observations=rows,
                registered=stored["registration"],
                source_version=base.digest(plan["sources"]),
                engine=plan["engine"],
                aligned=stored["aligned"],
                policy_episodes=len(trajectory),
                observed=len(rows),
                native=sum(r["success"] for r in rows),
                mean_score=round(100 * sum(r["score"] for r in rows) / len(rows), 3)
                if rows
                else None,
                resumed=bool(history),
            )
        assert not f.read(1)
    assert groups
    return dict(
        schedule=catalog["schedule"],
        study=expected["study"],
        task_count=len(limits),
        seed_count=len(seeds),
        required=sum(sum(p.values()) for p in limits.values()) * len(seeds),
        paired=len([x for x in limits.values() if "random" in x]),
        excluded=omitted,
        families={
            family: account(runs, limits, seeds)
            | dict(
                runs={
                    name: {k: v for k, v in r.items() if k != "observations"}
                    for name, r in runs.items()
                }
            )
            for family, runs in sorted(groups.items())
        },
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=base.REPORT)
    ap.add_argument("--catalog", type=Path, default=base.REPORT / "range/catalog.json")
    ap.add_argument("--bench", type=Path)
    ap.add_argument("--output", type=Path, default=base.REPORT / "range/coverage.json")
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()
    out = verify(a.report, base.read(a.catalog), a.bench)
    if a.write:
        store(a.output, out)
    assert base.read(a.output) == out
    for k, v in out["families"].items():
        print(
            k,
            v["tasks_touched"],
            v["tasks_finished"],
            v["task_seed_pairs_complete"],
            v["eligible_positions"],
            out["required"],
            v["beyond_cap"],
        )
