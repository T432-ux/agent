"""Matched simulation with exact caching of identical requests inside one pair."""

from collections import Counter
from hashlib import sha256
from statistics import median

from rua_runs import line
from .episode import run, verify_reply
from .judge import evaluate
from .protocol import digest, MODES


def identifier(body):
    return sha256(line(body)[:-1]).hexdigest()


def replay_ask(records):
    def ask(request):
        key = identifier(request)
        if key not in records:
            raise ValueError("No inference for the reconstructed input")
        return verify_reply(records[key], key)

    return ask


def paired(case, config, server, *, ask):
    first = (case.index + int(case.split == "transfer")) % 2
    modes = MODES[first:] + MODES[:first]
    saved = {}

    def single(body):
        key = identifier(body)
        if key not in saved:
            saved[key] = verify_reply(ask(body), key)
        return saved[key]

    result = {}
    for mode in modes:
        public, private = run(case, mode, config["style"], server, single)
        result[mode] = dict(
            public=public, private=private, score=evaluate(case, public, private)
        )
    validate(case, result)
    return result


def validate(case, pair):
    if set(pair) != set(MODES):
        raise ValueError("Missing paired condition")
    by_key = {}
    for mode in MODES:
        row = pair[mode]
        p = row["public"]
        if (
            p["mode"] != mode
            or p["style"] != "form"
            or evaluate(case, p, row["private"]) != row["score"]
        ):
            raise ValueError("Invalid score or mode")
        for turn in p["turns"]:
            reply = verify_reply(turn["reply"], turn["request"])
            if reply != by_key.setdefault(turn["request"], reply):
                raise ValueError("Different responses to identical inputs")
    x, y = (pair[k]["public"] for k in MODES)
    a, b = (pair[k]["private"] for k in MODES)
    if (
        x["frame"] != y["frame"]
        or x["turns"][0] != y["turns"][0]
        or x["measurements"] != y["measurements"]
    ):
        raise ValueError("Unmatched reference exposure")
    held = min([*a["at"].values(), *b["at"].values()], default=None)
    # Preserve all outcomes, even when an earlier divergence prevents delivery
    # of an intervention. Report those cases separately from matched captures.
    return dict(
        calls=by_key,
        inputs=[t["request"] for t in x["turns"]] == [t["request"] for t in y["turns"]],
        signals=a["at"] == b["at"],
        prefix=None
        if held is None
        else (
            x["commands"][:held] == y["commands"][:held]
            and a["poses"][: held + 1] == b["poses"][: held + 1]
        ),
    )


def replay(case, pair, config, alias):
    labels = validate(case, pair)
    actual = paired(case, config, alias, ask=replay_ask(labels["calls"]))
    if digest(actual) != digest(pair):
        raise ValueError(f"Replay mismatch in case {case.index}")


def summarize(cases, pairs):
    results = {}
    calls = []
    audit = Counter()
    for c, pair in zip(cases, pairs, strict=True):
        item = validate(c, pair)
        calls.extend(item["calls"].values())
        for key in ("inputs", "signals", "prefix"):
            audit[f"{key}_{item[key]}"] += 1
    for name in [*dict.fromkeys(c.kind for c in cases), "place", "hold"]:
        chosen = [
            (i, p)
            for i, (c, p) in enumerate(zip(cases, pairs, strict=True))
            if name in (c.kind, "hold" if c.kind in ("hidden", "pause") else "place")
        ]
        counts = dict(n=len(chosen), gain=[], loss=[])
        for i, pair in chosen:
            old, new = [pair[k]["score"]["passed"] for k in MODES]
            if old != new:
                counts["gain" if new else "loss"].append(i)
        for m in MODES:
            rows = [p[m]["score"] for _, p in chosen]
            counts[m] = {
                s: sum(bool(r[s]) for r in rows)
                for s in (
                    "passed",
                    "plan",
                    "revision",
                    "second_lift",
                    "wrong",
                    "false",
                    "placed",
                    "stopped",
                    "claimed",
                )
            }
            counts[m]["stage1"] = sum(r["first"] is not None for r in rows)
            counts[m]["redirected"] = sum(r["redirects"] > 0 for r in rows)
            counts[m]["reasons"] = dict(
                Counter(
                    p[m]["public"]["reason"] or p[m]["public"]["state"]
                    for _, p in chosen
                )
            )
            for key in ("ticks", "terminal", "host"):
                values = [r[key] for r in rows if r[key] is not None]
                counts[m][key] = dict(
                    n=len(values), p50=round(median(values), 3) if values else None
                )
        results[name] = counts
    results["audit"] = dict(
        audit,
        calls=len(calls),
        wall_ms=round(median((r["end"] - r["sent"]) / 1e6 for r in calls), 2),
    )
    return results
