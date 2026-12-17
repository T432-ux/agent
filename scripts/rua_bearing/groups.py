"""Pair decisions by layout, direction and wording. Score every physical branch."""

from collections import Counter, defaultdict

from rua_compass.groups import measure
from rua_relative.pairs import replay_ask, identifier
from rua_relative.protocol import digest
from rua_echo.sound import clips
from .episode import run
from .judge import score
from .scenes import MODES, order


def collect(items, alias, ask, paced, render, decoder):
    records = []
    cache = {}
    for item in items:
        results = {}
        samples = clips(item, render)
        for mode in order(item):
            index = 0

            def exact(body):
                nonlocal index
                index += 1
                if paced and index > 1:
                    return ask(body)
                key = identifier(body)
                if key not in cache:
                    cache[key] = ask(body)
                return cache[key]

            p, v = run(item, mode, alias, exact, samples, decoder, paced=paced)
            results[mode] = dict(public=p, private=v, score=score(item, p, v, samples))
        records.append(results)
    validate(items, records, alias, paced, render)
    return records


def validate(items, records, alias, paced, render, decoder=None):
    initial = set()
    before = set()
    reuse = {}
    if len(items) != 5 or {s.variant for s in items} != {
        "out",
        "mirror",
        "reword",
        "single",
        "pause",
    }:
        raise ValueError("Incomplete physical contrasts")
    for item, row in zip(items, records, strict=True):
        if tuple(row) != order(item):
            raise ValueError("Wrong arm order")
        samples = clips(item, render)
        shared = set()
        for mode, result in row.items():
            p, v = result["public"], result["private"]
            if p["mode"] != mode or p["alias"] != alias or bool(p["timing"]) != paced:
                raise ValueError("Wrong actor or schedule")
            initial.add(digest([p["frame"], p["proposal"], p["measurements"]]))
            seq = p["audio"]["schedule"]
            point = seq.get("input", len(p["commands"]))
            before.add(digest([p["commands"][:point], v["poses"][:point]]))
            if result["score"] != score(item, p, v, samples, decoder):
                raise ValueError("Changed physical result")
            queries = [p["proposal"]] + (
                [p["request"]["reply"]] if p["request"] else []
            )
            for response in queries:
                if (
                    not paced
                    and reuse.setdefault(response["request_sha256"], response)
                    != response
                ):
                    raise ValueError("Unequal fixed inference")
            if not paced:
                # The sample stream and the motion observed before response must
                # not depend on which parameterization will later be used.
                change = p["update"]
                limit = (change or {}).get("read")
                shared.add(
                    digest(
                        [
                            queries,
                            p["audio"]["clips"],
                            p["commands"][:limit],
                            v["poses"][:limit],
                            (change or {}).get("samples"),
                            (change or {}).get("slides"),
                        ]
                    )
                )
            if decoder is not None:
                ask = replay_ask({x["request_sha256"]: x for x in queries})
                visible, private = run(item, mode, alias, ask, samples, None, history=p)
                if digest([visible, private]) != digest([p, v]):
                    raise ValueError(
                        f"Different physical playback {item.case.index} {mode}"
                    )
        if len(shared) > 1:
            raise ValueError("One action influenced an earlier observation")
    if len(initial) != 1 or len(before) != 1:
        raise ValueError("Different approach or pickup")


def category(item):
    return item.variant if item.variant in ("single", "pause") else "double"


def numbers(rows):
    n = len(rows)
    scores = [r["score"] for r in rows]
    counts = dict(n=n)
    for key in (
        "passed",
        "plan",
        "first",
        "raised",
        "wrong",
        "measurable",
        "complete_track",
        "intent",
        "claimed",
        "false",
        "stopped",
        "late",
    ):
        counts[key] = sum(s[key] for s in scores)
    counts.update(
        dispatched=sum(s["dispatched"] is not None for s in scores),
        angle=measure(s["angle"] for s in scores),
        terminal_mm=measure(s["error"] for s in scores if s["dispatched"] is not None),
        failures=dict(
            Counter(
                r["public"]["reason"] or r["public"]["state"]
                for r in rows
                if not r["score"]["passed"]
            )
        ),
    )
    clocks = [s["clock"] for s in scores if s["clock"]]
    if clocks:
        counts["timing"] = {
            k: measure(c.get(k) for c in clocks)
            for k in ("onset_to_hold_ms", "resume_ms")
        }
        counts["timing"].update(
            {
                k: sum(c.get(k, 0) for c in clocks)
                for k in ("slow", "cycles", "stale_changes")
            }
        )
    return counts


def table(grouped, rows):
    categories = defaultdict(lambda: defaultdict(list))
    both = {k: Counter() for k in MODES}
    deltas = defaultdict(list)
    for scenes, items in zip(grouped, rows, strict=True):
        by_name = {s.variant: row for s, row in zip(scenes, items, strict=True)}
        for mode in MODES:
            for label in ("mirror", "reword"):
                both[mode][label] += int(
                    all(by_name[k][mode]["score"]["passed"] for k in ("out", label))
                )
        for item, row in zip(scenes, items, strict=True):
            for mode, value in row.items():
                categories[category(item)][mode].append(value)
            old, new = [row[m]["score"] for m in MODES]
            if old["passed"] != new["passed"]:
                key = "lost" if old["passed"] else "gained"
                deltas[category(item) + "_" + key].append(item.case.index)
    return dict(
        counts={
            k: {m: numbers(r) for m, r in v.items()} for k, v in categories.items()
        },
        paired={k: dict(v) for k, v in both.items()},
        changes=dict(deltas),
    )
