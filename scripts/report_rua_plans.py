"""Tabulate development questions without counting reused receipts as new inference."""

from collections import Counter
import argparse
import csv
import json
from statistics import median

from report_rua_stage6 import REPORT, ledger

FIXED = ("upright", "clauses", "phrases", "facts", "pact")
EXPANDED = ("horizon", "pact-gpu", "endpoint-gpu", "spancheck-gpu")
SHARED = ("terms", "contract", "crosscheck", "facets")


def data(name):
    root = REPORT / (name + "-probe")
    spec = json.loads((root / "protocol.json").read_bytes())
    rows = list(map(json.loads, (root / "answers.jsonl").read_bytes().splitlines()))
    return spec["cases"], [r for r in rows if isinstance(r.get("result"), str)]


def summarize(label, cohort, results, times=(), unique=0):
    count = Counter(results)
    wrong = count["wrong_object_or_order"] + count["wrong_contact"]
    operations = count["correct"] + count["stopped"] + wrong
    denied = count["declined"] + count["unsafe"]
    assert operations + denied == len(results)
    return dict(
        planner=label,
        cohort=cohort,
        distinct_requests=unique,
        operations=operations,
        correct=count["correct"],
        stopped=count["stopped"],
        wrong=wrong,
        should_refuse=denied,
        refused=count["declined"],
        wrongly_allowed=count["unsafe"],
        timed_operations=len(times),
        median_ms=round(median(times), 3) if times else None,
    )


def latency(r):
    calls = r["replies"].values()
    return (max(x["end"] for x in calls) - min(x["sent"] for x in calls)) / 1e6


def planning():
    for name in FIXED + EXPANDED + SHARED:
        cases, rows = data(name)
        result = [r["result"] for r in rows]
        assert len(rows) == len(cases) * (3 if name in FIXED else 1)
        unique = len({entry[0] for entry in cases})
        if name in SHARED:
            yield summarize(name, "development", result, unique=unique)
            continue
        for row in rows:
            assert (cases[row["case"]][1] == "reject") == (
                row["result"] in {"unsafe", "declined"}
            )

        def report(cohort, subset):
            times = [
                latency(r)
                for r in subset
                if cases[r["case"]][1] != "reject" and r["replies"]
            ]
            return summarize(name, cohort, [r["result"] for r in subset], times, unique)

        if name in FIXED:
            yield report("three_views", rows)
            for view in sorted({r["view"] for r in rows}):
                yield report(f"view_{view}", [r for r in rows if r["view"] == view])
        else:
            yield report("expanded", rows)
    with (REPORT / "sense-probes.csv").open() as f:
        rows = [r for r in csv.DictReader(f) if r["kind"] == "interpretation"]
    yield summarize(
        "sense",
        "development",
        [r["result"] for r in rows],
        unique=len({r["words"] for r in rows}),
    )


def matching():
    cases, raw = data("pact")
    later, full = data("pact-gpu")
    assert len(cases) == 14 and cases == later[:14]
    limited = [r for r in raw if r["view"] == 0]
    for (words, goal, tap), a, b in zip(cases, limited, full[:14], strict=True):
        assert a["case"] == b["case"] and a["view"] == b["view"] == 0

        def hashes(row):
            return {k: v["request_sha256"] for k, v in row["replies"].items()}

        assert hashes(a) == hashes(b)
        yield dict(
            case=a["case"],
            requirement=goal,
            tap=tap,
            words=words,
            original=a["result"],
            resident=b["result"],
            calls=len(a["replies"]),
            original_ms=round(latency(a), 3) if a["replies"] else None,
            resident_ms=round(latency(b), 3) if b["replies"] else None,
        )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    a = parser.parse_args()
    ledger("planning.csv", list(planning()), a.write)
    ledger("placement-timing.csv", list(matching()), a.write)
