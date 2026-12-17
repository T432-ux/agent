"""Small-motion contact interventions in an independent MuJoCo fixture."""

import argparse
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
import lzma
from math import isfinite, hypot
from pathlib import Path
import random
from statistics import median

from rua_dojo.protocol import digest, read, ROOT
from rua_runs import line, store
from rua_sight.protocol import sources
from verify_rua_sight_probe import DEV
from verify_rua_dojo import REPORT

if not __debug__:
    raise RuntimeError("Enable assertions")
DIRECTORY = REPORT / "glide/brake"
ORIGIN = "glide-first-27b-joined"
POLICIES = ("original", "fixed", "image", "combined")
SEED = 654183
SHIFTS = (0, -3, 3)


def sources_rgb():
    folder = REPORT / "glide"
    study = read(folder / "study.json")
    file = folder / "episodes.jsonl.xz"
    assert sha256(file.read_bytes()).hexdigest() == study["sha256"]
    with lzma.open(file, "rb") as f:
        for key in study["groups"]:
            raw = f.readline()
            if key == ORIGIN:
                name, lock, _, episodes, *_ = json.loads(raw)
                assert name == key and len(episodes) == 6
                result = {}
                for i, rows in enumerate(episodes):
                    tick = next(
                        e["tick"]
                        for row in rows
                        for e in row["events"]
                        if e["event"] == "measure"
                    )
                    assert rows[tick]["saved"]
                    result[f"{i:03d}"] = dict(
                        tick=tick,
                        head=rows[tick]["images"]["cam_head"],
                        state=digest(rows[0]["state"]),
                        layout=lock["protocol"]["layouts"][i],
                    )
                return result
    raise ValueError("Missing public observations")


def design():
    seeds = sources_rgb()
    development = []
    new = []
    rng = random.Random(SEED)
    for k in seeds:
        for i, mu in enumerate(DEV):
            development.append(
                dict(layout=k, mu=mu, rotate=0.0, shift=[0.0, 0.0], offset_mm=0)
            )
            # Each case is tested at three fixed mounting offsets. No value
            # is available to the controller or to its silhouette matcher.
            proposal = dict(
                layout=k,
                mu=rng.uniform(0.61, 1.47),
                rotate=rng.choice((-1, 1)) * rng.uniform(0.10, 0.39),
                shift=[rng.uniform(-0.019, 0.019), rng.uniform(-0.019, 0.019)],
            )
            new.extend(dict(proposal, offset_mm=s) for s in SHIFTS)
    paths = (
        "rua_steer_probe.py",
        "rua_brake/bench.py",
        "rua_brake/rule.py",
        "rua_brake/controller.py",
        "probe_rua_brake.py",
        "verify_rua_sight_probe.py",
    )
    code = sources() | {
        "scripts/" + s: sha256((ROOT / "scripts" / s).read_bytes()).hexdigest()
        for s in paths
    }
    return dict(
        source=seeds,
        files=code,
        seed=SEED,
        modes=list(POLICIES),
        development=development,
        new=new,
    )


def success(row):
    return (
        row["status"] == "finished"
        and row["gap_mm"] <= 7
        and abs(row["degrees"]) <= 7
        and row["rise_mm"] <= 10
    )


def compare_events(r):
    assert r["status"] in ("finished", "stopped")
    assert bool(r["reason"]) == (r["status"] == "stopped")
    assert 0 < r["steps"] <= 601
    assert all(isfinite(r[x]) for x in ("degrees", "gap_mm", "rise_mm"))
    assert abs(r["degrees"]) <= 180 and min(r["gap_mm"], r["rise_mm"]) >= 0
    policy = r["mode"]
    assert policy in POLICIES
    prev = -1
    batch = None
    nom = 0
    m = Counter()
    for ev in r["events"]:
        assert prev <= ev["tick"] <= r["steps"]
        prev = ev["tick"]
        key = ev["event"]
        if key == "measure":
            batch = None
        elif key == "propose":
            batch = None
            if "trim" in ev:
                nom += 1
                batch = ev
        elif key == "trim_path":
            assert policy != "original" and batch and ev["policy"] == policy
            assert batch["ticks"] == ev["length"] and ev["tick"] == batch["tick"]
            assert ev["margin"] in (0.0, 0.0035)
            assert not ev["margin"] or policy in ("fixed", "combined")
            assert (
                abs(
                    hypot(
                        *(
                            a - b
                            for a, b in zip(batch["end"], ev["end"][:2], strict=True)
                        )
                    )
                    - ev["margin"]
                )
                < 1e-8
            )
            m["paths"] += 1
            m["shortened"] += int(bool(ev["margin"]))
            last = 3
            stopped = False
        elif key == "trim_watch":
            assert policy in ("image", "combined") and not stopped and batch is not None
            assert ev["index"] == last + 1 and 4 <= ev["index"] < batch["ticks"]
            last = ev["index"]
            w = ev["reading"]
            assert w["status"] in {"edge", "unknown", "seen", "lost"}
            ready = (
                w["status"] == "seen"
                and w["area"] > 0
                and w["colour"] >= 0.5 * w["area"]
                and w["covered"] >= 0.86 * w["colour"]
                and abs(w["cross_mm"]) <= 12
                and abs(w["turn"]) <= 0.11
                and abs(ev["angle_left"]) <= 0.075 + 1e-10
                and -1.2 <= w["along_mm"] <= 12
            )
            assert ev["proposed"] == ready
            stopped = ev["release"]
            assert type(stopped) is bool and (not stopped or ready)
            m["observed"] += 1
            m["ended_early"] += int(stopped)
        else:
            raise ValueError("Unrecognized event")
    assert m["paths"] == (0 if policy == "original" else nom)
    m["trim"] = nom
    return m


def aggregate(group):
    ref = group["original"]
    result = {}
    for k, items in group.items():
        before = [success(r) for r in ref]
        after = [success(r) for r in items]
        assert len(before) == len(after)
        details = sum((compare_events(r) for r in items), Counter())
        result[k] = dict(
            n=len(after),
            passed=sum(after),
            gained=[i for i, a in enumerate(after) if a and not before[i]],
            lost=[i for i, a in enumerate(after) if not a and before[i]],
            lifted=sum(r["rise_mm"] > 10 for r in items),
            false_confirmation=sum(
                r["status"] == "finished" and not p for r, p in zip(items, after)
            ),
            steps=median(r["steps"] for r in items),
            gap=median(r["gap_mm"] for r in items),
            degrees=median(abs(r["degrees"]) for r in items),
            events=dict(details),
        )
    return result


def check(rows, plan, batch):
    assert len(rows) == len(plan[batch]) * len(POLICIES)
    baseline = {}
    if batch == "development":
        for file in ("design", "additional"):
            for r in read(REPORT / "glide/steer" / (file + ".json")):
                baseline[r["layout"], r["mu"]] = r
    groups = {}
    for index, entry in enumerate(rows):
        i, idx = divmod(index, len(POLICIES))
        mode = POLICIES[idx]
        case = plan[batch][i]
        assert entry["mode"] == mode and entry["case"] == case
        meta = plan["source"][case["layout"]]
        assert meta["head"] == entry["source"] and meta["tick"] == entry["source_tick"]
        assert meta["state"] == entry["initial_state"]
        if mode == "original" and batch == "development":
            orig = baseline[case["layout"], case["mu"]]
            old = dict(
                layout=case["layout"],
                mu=case["mu"],
                steps=entry["steps"],
                status=entry["status"],
                reason=entry["reason"],
                rise=round(entry["rise_mm"], 1),
                residual=entry["predictions"],
                gap=round(entry["gap_mm"], 2),
                turn=round(entry["degrees"], 2),
            )
            assert old == orig, (old, orig)
        level = str(case["offset_mm"])
        groups.setdefault(level, {}).setdefault(mode, []).append(entry)
    return {tag: aggregate(group) for tag, group in groups.items()}


def compute(source, plan, batch, raw, resume):
    from rua_brake.bench import trial

    if not resume:
        raw.mkdir(parents=True, exist_ok=False)
        store(raw / "manifest.json", dict(plan=digest(plan), batch=batch))
    assert read(raw / "manifest.json") == dict(plan=digest(plan), batch=batch)
    result = []
    for i, case in enumerate(plan[batch]):
        for m in POLICIES:
            fp = raw / (f"{i:03d}-" + m + ".json")
            if not fp.exists():
                value = trial(source, case, m)
                assert value["case"] == case and value["mode"] == m
                compare_events(value)
                temp = fp.with_suffix(".tmp")
                temp.write_bytes(line(value))
                temp.replace(fp)
            result.append(read(fp))
        if i % 4 == 3:
            print(i + 1, len(plan[batch]), flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, default=DIRECTORY)
    parser.add_argument("--batch", choices=("development", "new"))
    parser.add_argument("--source", type=Path)
    parser.add_argument("--raw", type=Path)
    parser.add_argument("--resume", action="store_true")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--sign", action="store_true")
    action.add_argument("--write", action="store_true")
    a = parser.parse_args()
    d = a.report
    p = d / "protocol.json"
    if a.sign:
        d.mkdir(parents=True, exist_ok=True)
        store(p, dict(when=datetime.now(timezone.utc).isoformat(), plan=design()))
    spec = read(p)
    plan = spec["plan"]
    assert plan == design()
    if a.sign:
        print(spec["when"], digest(spec))
        return
    if a.write and not a.source or a.source and not (a.raw and a.batch):
        parser.error("Need a batch and separate local run folder")
    for batch in [a.batch] if a.batch else ("development", "new"):
        history = d / (batch + ".jsonl.xz")
        scoring = d / (batch + ".json")
        if a.source:
            actual = compute(a.source, plan, batch, a.raw, a.resume)
        if a.write:
            report = check(actual, plan, batch)
            with lzma.open(history, "xb") as f:
                for row in actual:
                    f.write(line(row))
            store(
                scoring,
                dict(
                    source=digest(spec),
                    sha256=sha256(history.read_bytes()).hexdigest(),
                    stats=report,
                ),
            )
        score = read(scoring)
        assert (
            score["source"] == digest(spec)
            and score["sha256"] == sha256(history.read_bytes()).hexdigest()
        )
        with lzma.open(history, "rb") as f:
            rows = [json.loads(s) for s in f]
        if a.source:
            assert rows == actual
        assert score["stats"] == check(rows, plan, batch)
        for level, counts in score["stats"].items():
            for k, r in counts.items():
                print(
                    batch,
                    level,
                    k,
                    r["passed"],
                    r["n"],
                    r["lifted"],
                    r["false_confirmation"],
                    r["events"].get("ended_early", 0),
                    round(r["gap"], 2),
                    flush=True,
                )


if __name__ == "__main__":
    main()
