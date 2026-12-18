"""Pair by operator words across two disjoint sets of layouts, including early stops."""

import argparse
from collections import Counter
from hashlib import sha256
import json
import lzma
from math import dist
import re

from report_rua_stage6 import ledger
from rua_crossing.AgentCrossing.stimuli import REQUESTS
from rua_crossing.protocol import GOALS
from verify_rua_stage6 import REPORT, load

LABEL = "crossing-held-27b"
DESTINATION = {
    "return": "unchanged",
    "single": "spare",
    "exchange": "reversed",
    "hold": "suspended",
    "reject": "invalid",
}


def check_cohorts(data, old):
    p = data["study"]["protocol"]
    prior = old["study"]["protocol"]
    for field in (
        "task",
        "task_hash",
        "gpu",
        "endpoint",
        "engine",
        "repos",
        "assets",
        "env",
        "control",
    ):
        assert p[field] == prior[field], field
    assert prior["sources"].items() <= p["sources"].items()
    extra = set(p["sources"]) - set(prior["sources"])
    assert extra and all(f.startswith("scripts/rua_crossing/") for f in extra)
    assert p["intervention"]["trigger"] == prior["intervention"]["trigger"]
    assert set(p["layouts"]).isdisjoint(prior["layouts"])
    assert len(set(p["layouts"])) == 20 and p["development_ids"] == list(range(10))
    historical = REPORT.parent / "stage5/turns"
    path = historical / "episodes.jsonl.xz"
    assert (
        sha256(path.read_bytes()).hexdigest()
        == json.loads((historical / "study.json").read_text())["sha256"]
    )
    with lzma.open(path) as stream:
        (baseline,) = [
            r[1]["protocol"] for r in map(json.loads, stream) if r[0] == "turns-new-27b"
        ]
    assert baseline["seed"] == p["seed"] == 2
    assert baseline["task"] == p["task"] == "swap_blocks"
    assert baseline["layouts"] == p["layouts"][:10]


def adjudicate(reply):
    """Compare the two text readings before any local veto, without granting motion."""
    first = reply["operation"]["text"]
    last = reply["final"]["text"]
    a = re.fullmatch(r"Motion: (\w+)\. Press: (\w+)", first)
    b = re.fullmatch(r"End: (\w+)\. Taps: (\w+)", last)
    if not (a and b):
        return "unreadable"
    if a[1] == "reject" and b[1] == "invalid":
        return "both_decline"
    if a[1] not in DESTINATION or DESTINATION[a[1]] != b[1]:
        return "destination_conflict"
    if a[2] not in ("never", "once") or {"never": "zero", "once": "one"}[a[2]] != b[2]:
        return "contact_conflict"
    return "consistent"


def record(data, score):
    i = score["layout"]
    item = REQUESTS.index(score["words"])
    assert item == (i if i < 10 else (i + 3) % 10)
    assert list(GOALS[item]) == score["key"]
    rows = data["policy"][i]
    *steps, end = data["client"][i]
    event = end["change"]
    times = score.get("midcourse") or {}
    evidence = [e for r in rows for e in r["events"] if e["event"] == "amendment"]
    assert len(evidence) <= 1
    result = dict(
        layout=i,
        seen=int(i < 10),
        request=item,
        words=score["words"],
        goal="/".join(score["key"]),
        event=int(bool(event)),
        reply=int(bool(evidence)),
        strict=int(score["passed"]),
        physical=int(score["physical"]),
        reason=score["reason"],
        violations="|".join(map(str, score["violations"])),
    )
    if not event:
        assert not evidence and not times and not score["passed"]
        return result
    when = event["accepted"]
    (tick,) = [j for j, m in enumerate(steps) if not m["valid"]]
    new = [m for m in steps if m["committed"] is not None and m["committed"] >= when]
    stale = [m["seq"] for m in new if m["generation"] == 0]
    assert stale == times.get("stale", score.get("stale"))
    first = next((m for m in new if m["generation"]), None)
    first_hold = None
    if first and rows[first["seq"]]["phase"] == "hover":
        first_hold = round((first["committed"] - when) / 1e6, 3)
    if times:
        assert first_hold == times["first_hold_ms"]
    result.update(
        tick=tick,
        stale=len(stale),
        commands_after_change=len(new),
        first_hold_ms=first_hold,
        decision_ms=times.get("decision_ms"),
        first_motion_ms=times.get("first_motion_ms"),
        restore_mm=score.get("restore_mm"),
        extra_travel_mm=score.get("extra_travel_mm"),
        press_after="|".join(str(p["after"]) for p in score.get("presses", ())),
    )
    events = [
        e for r in rows[tick + 1 :] for e in r["events"] if e["event"] == "appearance"
    ]
    origin = steps[0]["scene"]["objects"]
    sites = steps[tick]["scene"]["objects"]
    lifted = [j for j, obj in enumerate(sites) if obj[2] - origin[j][2] > 0.03]
    result["airborne"] = len(lifted)
    if len(lifted) == 1:
        j = lifted[0]
        result["travel_mm"] = round(dist(sites[j][:2], origin[j][:2]) * 1000, 4)
        if events:
            result["patches"] = min(e["patches"] for e in events)
            result["drift_mm"] = round(
                1000
                * max(
                    dist(steps[e["tick"]]["scene"]["objects"][j], sites[j])
                    for e in events
                ),
                4,
            )
            if score.get("hover_mm") is not None:
                assert result["drift_mm"] == score["hover_mm"]
    if evidence:
        receipt = evidence[0]["receipt"]
        decision = evidence[0]["change"]
        result.update(
            action_reading=receipt["operation"]["text"],
            site_reading=receipt["final"]["text"],
            agreement=adjudicate(receipt),
            authorized=decision["scope"] if decision else None,
            contact=int(decision["press"]) if decision else None,
        )
    return result


def pairs(rows):
    assert len(rows) == 20
    for j, words in enumerate(REQUESTS):
        a, b = [r for r in rows if r["words"] == words]
        assert a["seen"] == 1 and not b["seen"] and a["request"] == b["request"] == j
        assert a["goal"] == b["goal"]
        out = dict(request=j, words=words, goal=a["goal"])
        for key in (
            "layout",
            "event",
            "reply",
            "strict",
            "agreement",
            "reason",
            "violations",
        ):
            out["seen_" + key] = a.get(key)
            out["fresh_" + key] = b.get(key)
        yield out


def run(write):
    data, scores = load(LABEL)
    old, _ = load("transit-held-27b")
    check_cohorts(data, old)
    rows = [record(data, score) for score in scores]
    ledger("crossing.csv", rows, write)
    ledger("crossing-pairs.csv", list(pairs(rows)), write)
    for seen in (1, 0):
        summary = Counter()
        for r in rows:
            if r["seen"] == seen:
                group = r["goal"].split("/")[0]
                summary[
                    group if group in ("reject", "hold") else "landing", r["strict"]
                ] += 1
        print("seen", seen, dict(summary))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    run(parser.parse_args().write)
