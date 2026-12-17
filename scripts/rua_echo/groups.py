"""Hold scenes constant, including all branches that end before speech arrives."""

from collections import defaultdict
from statistics import median

from rua_compass.groups import measure
from rua_relative.protocol import digest
from rua_relative.pairs import identifier, replay_ask
from .episode import run
from .judge import score
from .sound import clips
from .evidence import KINDS


def modes(paced):
    return KINDS[1:] if paced else KINDS


def order(item, paced):
    names = modes(paced)
    n = item.case.index % len(names)
    return names[n:] + names[:n]


def collect(items, alias, ask, paced, render, decoder):
    cache = {}
    results = []
    for scene in items:
        batch = {}
        data = clips(scene, render)
        for mode in order(scene, paced):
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

            pub, priv = run(scene, mode, alias, exact, data, decoder, paced=paced)
            grade = score(scene, pub, priv, data)
            batch[mode] = dict(public=pub, private=priv, score=grade)
        results.append(batch)
    validate(items, results, alias, paced, render)
    return results


def validate(items, results, alias, paced, render):
    initial = set()
    early = set()
    known = {}
    for scene, batch in zip(items, results, strict=True):
        if list(batch) != list(order(scene, paced)):
            raise ValueError("Unexpected order")
        data = clips(scene, render)
        common = set()
        for mode, entry in batch.items():
            p = entry["public"]
            a = entry["private"]
            if p["mode"] != mode or p["alias"] != alias or bool(p["timing"]) != paced:
                raise ValueError("Wrong policy")
            if score(scene, p, a, data) != entry["score"]:
                raise ValueError("Wrong score")
            initial.add(
                digest([p["proposal"], p["frame"], p["program"], p["measurements"]])
            )
            t = p["audio"]["schedule"].get("input", len(p["commands"]))
            early.add(digest([p["commands"][:t], a["poses"][: t + 1]]))
            if not paced:
                common.add(digest([p["audio"]["delivery"], p["audio"]["clips"]]))
                if p["request"]:
                    r = p["request"]["reply"]
                    if known.setdefault(r["request_sha256"], r) != r:
                        raise ValueError("Unmatched response")
        if len(common) > 1:
            raise ValueError("Inconsistent fixed-time ASR")
    if len(initial) != 1 or len(early) != 1:
        raise ValueError("Different initial decision or motion")
    indexed = {item.variant: row for item, row in zip(items, results, strict=True)}
    if len(items) != 5 or set(indexed) != {
        "out",
        "mirror",
        "reword",
        "single",
        "pause",
    }:
        raise ValueError("Missing controls")
    if not paced:
        for mode in modes(False):
            left = indexed["out"][mode]
            right = indexed["mirror"][mode]
            a = left["public"]
            b = right["public"]
            if a["audio"]["delivery"] != b["audio"]["delivery"]:
                raise ValueError("Speech changed with future direction")
            time = left["private"]["at"].get("touch")
            if time is None:
                continue
            if (
                left["private"]["poses"][: time + 1]
                != right["private"]["poses"][: time + 1]
            ):
                raise ValueError("Different pose before the first slide")

            def prefix(pub):
                return [
                    v
                    for v in (pub["update"] or {}).get("samples", [])
                    if v["tick"] <= time
                ]

            if prefix(a) != prefix(b):
                raise ValueError("Different images before the first slide")


def run_again(item, row, render, decoder):
    p = row["public"]
    clips_in = clips(item, render)
    replies = [p["proposal"]] + ([p["request"]["reply"]] if p["request"] else [])
    answer = replay_ask({r["request_sha256"]: r for r in replies})
    score(item, p, row["private"], clips_in, decoder)
    y, z = run(
        item,
        p["mode"],
        p["alias"],
        answer,
        clips_in,
        None,
        paced=bool(p["timing"]),
        history=p,
    )
    if digest([y, z]) != digest([p, row["private"]]):
        raise ValueError("Different observations, decisions or commands during replay")


def summarize(groups, rows, alias, paced, render):
    categories = defaultdict(list)
    paired = defaultdict(int)
    changed = defaultdict(list)
    for items, episodes in zip(groups, rows, strict=True):
        validate(items, episodes, alias, paced, render)
        by_kind = {x.variant: y for x, y in zip(items, episodes, strict=True)}
        for m in modes(paced):
            for name, twin in (("direction", "mirror"), ("word", "reword")):
                paired[m, name] += int(
                    all(by_kind[k][m]["score"]["passed"] for k in ("out", twin))
                )
        for c, entries in zip(items, episodes, strict=True):
            key = (
                "pause"
                if c.which == "pause"
                else ("single" if c.variant == "single" else "double")
            )
            for mode, v in entries.items():
                categories[key, mode].append(v)
            if not paced:
                a = entries["ends"]["score"]["passed"]
                b = entries["film"]["score"]["passed"]
                if a != b:
                    changed["gained" if b else "lost"].append(c.case.index)
    summary = dict(
        layouts=len(groups),
        difference=dict(changed),
        pairs={
            m: {k: paired[m, k] for k in ("direction", "word")} for m in modes(paced)
        },
    )
    for (k, mode), entries in categories.items():
        vals = [x["score"] for x in entries]
        counts = {
            q: sum(bool(v[q]) for v in vals)
            for q in (
                "first_plan",
                "first",
                "entered",
                "requested",
                "revision",
                "seen",
                "passed",
                "wrong",
                "false",
                "claimed",
            )
        }
        counts.update(
            n=len(entries),
            overlap=sum(v["packets_together"] > 0 for v in vals),
            moved=sum(v["dispatched"] is not None for v in vals),
            net=measure(v["net_mm"] for v in vals),
        )
        if paced:
            clocks = [v["clock"] for v in vals]
            counts["clock"] = {
                key: measure(c.get(key) for c in clocks)
                for key in ("onset_to_hold_ms", "hold_ms", "resume_ms")
            }
            counts["clock"].update(
                slow=sum(c["slow"] for c in clocks),
                cycles=sum(c["cycles"] for c in clocks),
                stale=sum(c.get("stale_changes", 0) for c in clocks),
            )
            accepted = [
                v["clock"]["resume_ms"]
                for v in vals
                if v["passed"] and v["dispatched"] is not None
            ]
            counts["clock"]["accepted_median_ms"] = (
                None if not accepted else round(median(accepted), 3)
            )
        summary.setdefault(k, {})[mode] = counts
    return summary
