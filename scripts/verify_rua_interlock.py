"""Force an input between the last poll and one MuJoCo step on recorded approaches and carries."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import lzma
import math
from pathlib import Path
import sys
import time

from verify_rua_stream import REPORT, ARCHIVE, ROOT, fingerprint, read, stats

FILES = (
    "scripts/rua_console/interlock.py",
    "scripts/rua_console/console.py",
    "scripts/rua_screen/webpad.py",
    "scripts/rua_stream/world.py",
)
KINDS = ("redirect", "carry", "cancel", "stop")
ARMS = ("poll", "guard", "quiet")


def select(archive):
    with lzma.open(archive, "rt") as f:
        for line in f:
            name, m, records = json.loads(line)
            if not (
                name.startswith(("live-", "json-"))
                and ("-reserve-" in name or "-extension-" in name)
            ):
                continue
            for c, r in zip(m["cases"], records, strict=True):
                if c["family"] not in KINDS:
                    continue
                i = r["change"]["tick"] - 1
                assert r["ticks"][i]["phase"] == (
                    "carry" if c["family"] == "carry" else "approach"
                )
                yield name, c, r, i


def evaluate(source, executor):
    from console import Bus
    from interlock import Output
    from world import World, Layout

    name, c, r, i = source
    stimulus = {"key": "stop"} if c["family"] == "stop" else {"text": c["update"]}
    trace = r["ticks"]
    case = dict(
        batch=name,
        case=c["name"],
        family=c["family"],
        index=i,
        observed_in_original=trace[i]["issued"] >= r["change"]["at"],
    )
    for mode in ARMS:
        bus = Bus("4b")
        out = Output()
        with World(Layout.parse(c["layout"])) as world:
            for row in trace[:i]:
                world.step(row["command"])
            current = world.read()
            assert current.tolist() == trace[i]["actual"]
            out.previous[:] = trace[i - 1]["command"]
            candidate = trace[i]["command"]
            assert bus.poll() is None
            polled = time.monotonic_ns()
            # Synchronize with a real second writer. No delays or random timing.
            if mode != "quiet":
                executor.submit(bus.post, stimulus).result(timeout=5)
            if mode == "poll":
                sent = candidate
                blocked = False
                issued = time.monotonic_ns()
                world.step(sent)
            else:
                sent, blocked, issued = out.step(bus, world, candidate, automated=True)
                sent = sent.tolist()
            event = bus.poll()
            if mode != "quiet":
                assert (event[0], event[1]) == next(iter(stimulus.items()))
                assert polled <= event[2] <= issued
            else:
                assert event is None
            case[mode] = dict(
                command=sent, blocked=blocked, after=world.read().tolist()
            )
    return case


def check(source, case):
    name, c, r, i = source
    rows = r["ticks"]
    actual = rows[i]["actual"]
    assert (case["batch"], case["case"], case["family"], case["index"]) == (
        name,
        c["name"],
        c["family"],
        i,
    )
    assert case["observed_in_original"] == (rows[i]["issued"] >= r["change"]["at"])
    assert case["poll"] == case["quiet"]
    assert not case["quiet"]["blocked"] and case["guard"]["blocked"]
    assert case["quiet"]["command"] == rows[i]["command"]
    assert case["quiet"]["after"] == rows[i + 1]["actual"]
    expected = actual[:]
    if c["family"] == "carry":
        assert rows[i - 1]["command"][6] <= 0.009 and actual[6] >= 0.014
        expected[6] = rows[i - 1]["command"][6]
    assert math.dist(expected, case["guard"]["command"]) < 1e-8

    def travel(k):
        return 1e3 * math.dist(actual[:3], case[k]["after"][:3])

    return dict(
        case=case["case"],
        batch=name,
        family=c["family"],
        prior=case["observed_in_original"],
        early_mm=travel("poll"),
        held_mm=travel("guard"),
        changed=math.dist(case["poll"]["command"], case["guard"]["command"]) > 1e-7,
    )


def summary(rows):
    result = {}
    for k in ("all", *KINDS):
        rs = [r for r in rows if k == "all" or r["family"] == k]
        result[k] = dict(
            n=len(rs),
            natural=sum(r["prior"] for r in rs),
            distinct=sum(r["changed"] for r in rs),
            prior_mm=stats(r["early_mm"] for r in rs),
            gated_mm=stats(r["held_mm"] for r in rs),
        )
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--report", type=Path, default=REPORT)
    p.add_argument("--simulate", action="store_true")
    p.add_argument("--create", action="store_true")
    args = p.parse_args()
    archive = args.report / ARCHIVE
    meta = dict(
        archive=fingerprint(archive), sources={k: fingerprint(ROOT / k) for k in FILES}
    )
    path = args.report / "interlock.json"
    if args.create or args.simulate:
        sys.path[:0] = [str(ROOT / "scripts/rua_console")]
    saved = [] if args.create else read(path)["cases"]
    cases = []
    rows = []
    with ThreadPoolExecutor(1) as executor:
        for i, source in enumerate(select(archive)):
            case = (
                evaluate(source, executor) if args.create or args.simulate else saved[i]
            )
            rows.append(check(source, case))
            cases.append(case)
    assert len(cases) == 128 and all(
        sum(r["family"] == k for r in rows) == 32 for k in KINDS
    )
    data = dict(**meta, summary=summary(rows), cases=cases)
    if args.create:
        with path.open("x", encoding="utf8") as out:
            json.dump(
                data, out, ensure_ascii=False, allow_nan=False, separators=(",", ":")
            )
            out.write("\n")
    assert read(path) == data
    print(json.dumps(data["summary"], indent=2))
    print(
        "Verified matched single-step interventions. No inference or hardware connected."
    )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without -O")
    main()
