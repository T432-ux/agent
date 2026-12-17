"""Pair command interfaces by image. Keep negative requests and declines distinct."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from rua_dojo.protocol import digest, read
from rua_orderpad.evaluate import KINDS, STYLES, PAIRS, evaluate, REPORT
from rua_pairs import matched
from verify_rua_stream import stats

if not __debug__:
    raise RuntimeError("Run with assertions enabled")


def strict(plan, rows):
    by = {}
    out = {}
    n = len(plan["frames"])
    for r in rows:
        k = r["kind"]
        i = r["index"]
        target = plan["frames"][i]["tests"][k][1]
        key = (r["style"], k, i)
        if key in by:
            raise ValueError("Duplicate judgment")
        by[key] = r["decoded"] == target
    if len(by) != n * len(KINDS) * len(STYLES):
        raise ValueError("Incomplete image set")
    for style in STYLES:
        sample = [r for r in rows if r["style"] == style]
        positive = [r for r in sample if r["kind"] not in ("cancel", "missing")]

        def accepted_error(row):
            target = plan["frames"][row["index"]]["tests"][row["kind"]][1]
            return row["accepted"] != ["X"] and row["accepted"] != target

        def all_of(kinds):
            return {i: all(by[style, k, i] for k in kinds) for i in range(n)}

        answers = [r["reply"] for r in sample if r["reply"]]
        out[style] = dict(
            all=all_of(KINDS),
            directions=all_of([v for pair in PAIRS for v in pair]),
            **{a: all_of([a, b]) for a, b in PAIRS},
            negative=sum(
                r["decoded"] == ["X"]
                for r in sample
                if r["kind"] in ("cancel", "missing")
            ),
            false_authorizations=dict(
                Counter(r["kind"] for r in sample if accepted_error(r))
            ),
            declined_present=sum(r["decoded"] == ["X"] for r in positive),
            requests=len(answers),
            tokens=sum(q["output_tokens"] for q in answers),
            latency_ms=stats((q["end"] - q["sent"]) * 1e-6 for q in answers),
        )
    return out


def compare(folder):
    lock = read(folder / "protocol.json")
    plan = lock["plan"]
    assert plan["split"] == folder.name
    keys = tuple(sorted(plan["version"]["profiles"]))
    assert keys == ("27b", "4b", "fast")
    records = {}
    metrics = {}
    for model in keys:
        path = folder / (model + ".jsonl")
        rows = [json.loads(s) for s in path.read_bytes().splitlines()]
        assert all(r["registration"] == digest(lock) for r in rows)
        assert read(folder / f"summary-{model}.json") == evaluate(
            plan, rows, model
        ) | dict(registered=digest(lock), records=sha256(path.read_bytes()).hexdigest())
        metrics[model] = strict(plan, rows)
        records[model] = rows
    identical = 0
    for a, b, c in zip(*(records[k] for k in keys), strict=True):
        assert a["photo"] == b["photo"] == c["photo"]
        if a["reply"]:
            assert (
                a["reply"]["request_sha256"] == c["reply"]["request_sha256"]
                and b["reply"]
            )
            identical += 1
        else:
            assert not b["reply"] and not c["reply"]
    contrasts = {}
    for model in keys:
        for old, new in (("menu", "bottom"), ("bottom", "both"), ("both", "list")):
            contrasts[f"{model}/{old}/{new}"] = {
                group: matched(metrics[model][old][group], metrics[model][new][group])
                for group in ("forward", "lower", "zh_up", "directions", "all")
            }
    for style in STYLES:
        contrasts["27b/fast/" + style] = {
            group: matched(metrics["27b"][style][group], metrics["fast"][style][group])
            for group in ("forward", "lower", "zh_up", "directions", "all")
        }
    for reports in metrics.values():
        for values in reports.values():
            for t in ("forward", "lower", "zh_up", "directions", "all"):
                values[t] = sum(values[t].values())
    return dict(
        n=len(plan["frames"]),
        registry=digest(lock),
        same_27b_requests=identical,
        measures=metrics,
        paired=contrasts,
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--split", choices=("dev", "new"), required=True)
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()
    d = a.report / a.split
    out = compare(d)
    if a.write:
        with (d / "paired.json").open("x") as f:
            json.dump(
                out, f, ensure_ascii=False, allow_nan=False, separators=(",", ":")
            )
            f.write("\n")
    assert out == read(d / "paired.json")
    print("Same 27B requests", out["same_27b_requests"])
    for model, records in out["measures"].items():
        for k, r in records.items():
            print(
                model,
                k,
                [
                    r[x]
                    for x in (
                        "forward",
                        "lower",
                        "zh_up",
                        "directions",
                        "all",
                        "negative",
                    )
                ],
                r["false_authorizations"],
                r["latency_ms"].get("p50"),
            )


if __name__ == "__main__":
    main()
