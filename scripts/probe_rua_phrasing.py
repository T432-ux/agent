"""Diagnose a held-correction false refusal. No model, controller or network."""

import argparse
import json
from collections import Counter

from probe_rua_timeline import cases, images, picture
from report_rua_stage6 import ledger
from rua_phrasing.consent import compare
from rua_revised.readback import decide, observe
from rua_sighting.readback import agree
from verify_rua_stage6 import load, REPORT


def check(source, i, words, scope, press, receipt):
    target = None if scope == "reject" else dict(scope=scope, press=press == "end")
    before = agree(receipt, words)
    after = compare(receipt, words)
    return dict(
        source=source,
        sample=i,
        words=words,
        expected=scope,
        tap=press,
        operation=receipt["operation"]["text"],
        final=receipt["final"]["text"],
        original=(before or {}).get("scope", "stop"),
        candidate=(after or {}).get("scope", "stop"),
        original_correct=int(before == target),
        candidate_correct=int(after == target),
        changed=int(before != after),
        newly_wrong=int(after != target and after is not None and before != after),
    )


def amended():
    data, outcomes = load("revised-held-27b")
    for rows, result in zip(data["policy"], outcomes, strict=True):
        (change,) = [e for r in rows for e in r["events"] if e["event"] == "amendment"]
        receipt = change["receipt"]
        words = result["words"]
        assert agree(receipt, words) == result["amended"]
        yield check("revised", result["layout"], words, *result["key"], receipt)


def earlier():
    prior = list(
        map(
            json.loads,
            (REPORT / "sighting-probe/answers.jsonl").read_bytes().splitlines(),
        )
    )
    photos = list(images())
    for i, ((layout, kind, words, scope, press), item) in enumerate(
        zip(cases(), prior, strict=True)
    ):
        assert (layout, kind) == (item["source"], item["kind"])
        condition = kind if kind in ("empty", "open") else "raised"
        a, b = [picture(photos[layout][name][0]) for name in ("closed", condition)]
        receipts = item["receipts"]
        original = dict(
            operation=receipts["operation"],
            final=receipts["final"],
            visual=observe(a, b),
        )
        _, logged = decide(a, b, words, "27b", log=original)
        yield check("tracking", i, words, scope, press, logged)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions are required")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    rows = [*amended(), *earlier()]
    ledger("phrasing.csv", rows, p.parse_args().write)
    print(Counter((r["source"], r["changed"], r["newly_wrong"]) for r in rows))
