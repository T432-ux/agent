"""Compare deployments on exactly the same recorded impressions."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from collections import Counter

from rua_dojo_words import REPORT, read, version, digest, summarize, save, FAMILIES


def compare(report):
    lock = read(report / "protocol.json")
    plan = lock["plan"]
    assert plan["version"] == version()
    data = {}
    for name in ("4b", "27b", "fast"):
        path = report / (name + ".jsonl")
        rows = [json.loads(s) for s in path.read_bytes().splitlines()]
        assert len(rows) == 200
        assert read(report / f"summary-{name}.json") == dict(
            registered=digest(lock),
            records=sha256(path.read_bytes()).hexdigest(),
            dev=summarize(plan, rows, range(5)),
            earlier=summarize(plan, rows, range(5, 50)),
        )
        for r, (i, k) in zip(rows, plan["order"], strict=True):
            assert (r["index"], r["kind"], r["model"], r["registration"]) == (
                i,
                k,
                name,
                digest(lock),
            )
            assert 1 <= len(r["calls"]) <= 2
        data[name] = {(r["index"], r["kind"]): r for r in rows}
    photos = {}
    for i, k in plan["order"]:
        x, y, z = [data[n][i, k]["calls"][0] for n in ("4b", "27b", "fast")]
        assert (
            x["image_sha256"]
            == y["image_sha256"]
            == z["image_sha256"]
            == photos.setdefault(i, x["image_sha256"])
        )
        assert y["request_sha256"] == z["request_sha256"]
    assert len(photos) == 50

    def paired(name, field, i, tests):
        return all(
            data[name][i, k][field] == plan["rows"][i]["tasks"][k][1] for k in tests
        )

    def changes(field, tests):
        return dict(
            Counter(
                "".join(
                    str(int(paired(name, field, i, tests))) for name in ("27b", "fast")
                )
                for i in range(5, 50)
            )
        )

    return dict(
        registered=digest(lock),
        identical_first_images=200,
        identical_first_requests_27b_fast=200,
        earlier={
            k: dict(
                bidirectional=changes(k, ("forward", "reverse")),
                all_four=changes(k, FAMILIES),
            )
            for k in ("first", "accepted")
        },
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()
    if not __debug__:
        ap.error("Assertions are required")
    result = compare(a.report)
    out = a.report / "paired.json"
    if a.write:
        save(out, result)
    assert read(out) == result
    print(result)


if __name__ == "__main__":
    main()
