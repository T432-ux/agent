"""Restrict numeric proposals before steering without supplying a target."""

from collections import defaultdict
from unittest.mock import patch

from rua_bearing import control2d, episode
from rua_bearing.groups import numbers, category
from rua_bearing.judge import score
from rua_echo.sound import clips
from rua_relative.pairs import replay_ask, identifier
from rua_relative.protocol import digest
from .listening import permits, magnitude
from .scenes import order

REFUSAL = "No matching explicit quantity in the transcript"


class Evidence(control2d.Correction):
    def observe(self, tick, shot):
        select = control2d.select

        def checked(arm, reply, events, mode):
            if not permits(" ".join(self.words), reply):
                raise ValueError(REFUSAL)
            return select(arm, reply, events, mode)

        with patch.object(control2d, "select", checked):
            super().observe(tick, shot)


def run(item, arm, alias, ask, pcm, model, *, history=None):
    correction = Evidence if arm == "check" else control2d.Correction
    with patch.object(episode, "Correction", correction):
        return episode.run(item, "vector", alias, ask, pcm, model, history=history)


def collect(group, alias, ask, render, models):
    cache = {}

    def reuse(q):
        key = identifier(q)
        if key not in cache:
            cache[key] = ask(q)
        return cache[key]

    rows = []
    for item in group:
        pcm = clips(item, render)
        row = {}
        for arm in order(item):
            p, v = run(item, arm, alias, reuse, pcm, models[arm])
            row[arm] = dict(public=p, private=v, score=score(item, p, v, pcm))
        rows.append(row)
    return rows


def fields(p, s):
    spoken = " ".join(x["text"] for x in p["audio"]["delivery"] if x["kind"] == "final")
    return dict(
        transcript=spoken,
        cm=magnitude(spoken),
        reply=s["reply"],
        blocked=p["reason"] == REFUSAL,
        acted=s["dispatched"] is not None,
    )


def verify(group, rows, alias, render, models=None):
    prior = set()
    cache = {}
    for item, row in zip(group, rows, strict=True):
        if list(row) != list(order(item)):
            raise ValueError("Wrong order or missing trial")
        pcm = clips(item, render)
        metric = set()
        for arm, record in row.items():
            p, v, s = record["public"], record["private"], record["score"]
            if p["mode"] != "vector" or p["alias"] != alias:
                raise ValueError("Different deployment")
            model = models[arm] if models else None
            if score(item, p, v, pcm, model) != s:
                raise ValueError("Different physical score")
            seq = p["audio"]["schedule"]
            cut = seq.get("input", len(p["commands"]))
            prior.add(
                digest(
                    [p["proposal"], p["frame"], p["commands"][:cut], v["poses"][:cut]]
                )
            )
            queries = [p["proposal"]] + (
                [p["request"]["reply"]] if p["request"] else []
            )
            saved = {}
            for q in queries:
                key = q["request_sha256"]
                if cache.setdefault(key, q) != q:
                    raise ValueError("Unequal matched model reply")
                saved[key] = q
            if arm in ("metric", "check"):
                limit = (p["update"] or {}).get("read")
                # If no answer was consumed the two controllers cannot diverge.
                metric.add(
                    digest(
                        [
                            queries,
                            p["commands"][:limit],
                            v["poses"][:limit],
                            p["audio"]["delivery"],
                            p["audio"]["clips"],
                        ]
                    )
                )
            f = fields(p, s)
            if (
                arm == "check"
                and f["acted"]
                and not permits(f["transcript"], s["reply"])
            ):
                raise ValueError("Unauthorized change of target")
            if models:
                p2, v2 = run(item, arm, alias, replay_ask(saved), pcm, None, history=p)
                if digest([p, v]) != digest([p2, v2]):
                    raise ValueError("Different physical playback")
        if len(metric) != 1:
            raise ValueError("Different history before the quantity check")
    if len(prior) != 1:
        raise ValueError("Different approach")


def table(groups, rows):
    categories = defaultdict(lambda: defaultdict(list))
    details = []
    for items, block in zip(groups, rows, strict=True):
        for item, row in zip(items, block, strict=True):
            r = dict(
                index=item.case.index,
                layout=item.layout_index,
                variant=item.variant,
                group=category(item),
                words=item.case.edit,
            )
            for arm, rec in row.items():
                categories[category(item)][arm].append(rec)
                s = rec["score"]
                r[arm] = dict(
                    **fields(rec["public"], s),
                    passed=s["passed"],
                    false=s["false"],
                    wrong=s["wrong"],
                )
            details.append(r)
    counts = {k: {m: numbers(r) for m, r in v.items()} for k, v in categories.items()}
    for key, group in counts.items():
        for m, stats in group.items():
            stats["blocked"] = sum(
                r[m]["blocked"] for r in details if r["group"] == key
            )
    differences = {}
    for old, new in (("plain", "metric"), ("metric", "check"), ("plain", "check")):
        differences[old + "-" + new] = {
            name: [
                r["index"]
                for r in details
                if int(r[new]["passed"]) - int(r[old]["passed"]) == value
            ]
            for name, value in (("gained", 1), ("lost", -1))
        }
    return dict(counts=counts, differences=differences, details=details)
