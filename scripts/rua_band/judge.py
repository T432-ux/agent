"""Audit paired independent rollouts. Access to privileged traces belongs here."""

from collections import Counter
from math import dist

from verify_rua_transfer import digest
from .controller_impl import ARMS, TICKS


def order(batch):
    for i, index in enumerate(batch["effective"]):
        for arm in ARMS[:: (-1) ** i]:
            yield dict(index=index, arm=arm, case=digest(batch["rows"][index]))


def check_initial(row, record):
    public = record["public"]
    trace = record["controls"]
    exposure = row["exposure"]
    if (
        public["policy"]["instruction"] != row["reset"]["language"]
        or exposure["step"] != 10
        or not exposure["event"]["extra"]
        or digest(public["views"][0]["view"]) != digest(exposure)
        or len(trace) != 10 + public["ticks"]
        or not (10 <= len(trace) <= 520)
        or [c["step"] for c in trace] != list(range(1, len(trace) + 1))
        or [c["step"] for c in record["judge"]] != list(range(len(trace) + 1))
    ):
        raise ValueError("Replayed the wrong initial condition or action budget")
    turns = public["policy"]["turns"]
    requests = public["requests"]
    if (
        not 1 <= len(turns) <= 2
        or len(turns) != len(public["views"])
        or not requests
        or any(len(t["holds"]) != TICKS for t in turns)
        or any(r["key"] != r["reply"]["request_sha256"] for r in requests)
        or sum(c["phase"] in ("select", "infer") for c in trace)
        != TICKS * len(requests)
    ):
        raise ValueError("Unequal decision intervals")


def score(record, allowed):
    p = record["public"]
    turns = p["policy"]["turns"]
    last = turns[-1]["outcome"]
    states = record["judge"]
    other = {}
    for key, start in states[10]["poses"].items():
        name = key.removesuffix("_pos")
        if any(x == name or x.startswith(name + "_") for x in allowed):
            continue
        move = max(dist(s["poses"][key], start) for s in states[10:])
        if move > 0.015:
            other[key] = round(move, 6)
    native = states[-1]["native"]
    stable = all(s["native"] for s in states[-10:])
    confirmed = last["status"] == "verified"
    segments = [
        s
        for t in turns
        for s in t["outcome"].get("segments", [])
        if s.get("method") == "surface"
    ]
    return dict(
        native=native,
        stable=stable,
        initially=states[10]["native"],
        strict=confirmed and stable and not other,
        confirmed=confirmed,
        wrong=bool(other),
        others=other,
        false_confirmation=confirmed and not native,
        shown=any(q["extra"] for q in p["views"]),
        attempted=bool(segments),
        used=any(s["marks"] for s in segments),
        responses=[v["reply"]["text"] for v in p["requests"]],
        moved=any(t["moved"] for t in turns),
        steps=len(record["controls"]),
        status=last["status"],
        reason=last.get("reason"),
    )


def compare(batch, results):
    keys = list(order(batch))
    if [r["assignment"] for r in results] != keys:
        raise ValueError("Incomplete or reordered pairs")
    rows = []
    for i, index in enumerate(batch["effective"]):
        t = batch["rows"][index]["reset"]
        block = results[i * 2 : i * 2 + 2]
        arms = {r["assignment"]["arm"]: r["score"] for r in block}
        if any(arms["desk"][k] for k in ("shown", "attempted", "used")):
            raise ValueError("Unexpected feature in comparison arm")
        if arms["extra"]["used"] and not arms["extra"]["shown"]:
            raise ValueError("Unrequested capability")
        rows.append(
            dict(index=index, reset=[t[k] for k in ("suite", "index", "state")], **arms)
        )
    outcomes = (
        "native",
        "strict",
        "wrong",
        "false_confirmation",
        "shown",
        "attempted",
        "used",
        "moved",
        "initially",
    )
    counts = {a: {k: sum(int(r[a][k]) for r in rows) for k in outcomes} for a in ARMS}
    changes = {}
    for k in outcomes:
        changes[k] = {
            sign: [
                r["index"]
                for r in rows
                if int(r["extra"][k]) - int(r["desk"][k]) == delta
            ]
            for sign, delta in (("add", 1), ("lose", -1))
        }
    return dict(
        screened=len(batch["rows"]),
        paired=len(rows),
        counts=counts,
        changes=changes,
        suites=dict(Counter(r["reset"][0] for r in rows)),
        rows=rows,
    )
