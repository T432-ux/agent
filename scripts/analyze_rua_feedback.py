"""Describe replication across two disjoint same-layout comparisons.

The two study-level pairings remain the primary records. Conditioning on
both controllers' outputs is diagnostic only. Record the timing cost
separately for episodes where both controllers actually succeeded.
"""

import argparse
from collections import Counter
import json
from pathlib import Path
from statistics import median

from compare_rua_dojo import collect, paired, REPORT, digest, read
from rua_pairs import matched


def timing(items):
    if not items:
        return None
    return dict(
        n=len(items),
        median_s=round(median(v["elapsed_ms"] for v in items) / 1e3, 3),
        median_steps=median(v["steps"] for v in items),
        calls=sum(v["model_calls"] for v in items),
        seeks=sum(v["events"].get("seek", 0) for v in items),
        handoffs=sum(v["events"].get("handoff", 0) for v in items),
        false_finish=sum(
            v["terminal"] == "finished" and not v["native"] for v in items
        ),
    )


def describe(rows):
    def cases(keys):
        if not keys:
            return None
        return matched(
            {k: rows[k][0]["native"] for k in keys},
            {k: rows[k][1]["native"] for k in keys},
        )

    def reasons(which, keys):
        return dict(
            Counter(
                rows[k][which]["reason"] or rows[k][which]["terminal"] for k in keys
            )
        )

    def costs(keys):
        return {
            tag: timing([rows[k][i] for k in keys])
            for i, tag in enumerate(("original", "feedback"))
        }

    total = cases(list(rows))
    ids = total["ids"]
    agreed = [
        k
        for k, (a, b, _) in rows.items()
        if all((row["colour_order"] or {}).get("matched") for row in (a, b))
    ]
    visibility = [
        k
        for k, (a, b, _) in rows.items()
        if all((r["colour_order"] or {}).get("available") for r in (a, b))
    ]
    exact = [k for k, (_, _, equal) in rows.items() if equal]
    return dict(
        complete=total,
        same_pixels=cases(exact),
        both_visible=cases(visibility),
        both_orders_matched=cases(agreed),
        recovered_from=reasons(0, ids["gained"]),
        newly_failed_on=reasons(1, ids["lost"]),
        persistent_failures={
            "original": reasons(0, ids["neither"]),
            "feedback": reasons(1, ids["neither"]),
        },
        all_costs=costs(list(rows)),
        both_passed_costs=costs(ids["both"]),
    )


def pool(batches, pairs, *, size=50):
    charts = {}
    stamps = {}
    known = set()
    combined = {}
    registrations = {}
    for old, new in pairs:
        x, y = batches[old], batches[new]
        q = paired(x, y)
        if (
            q["task"] != "stack_blocks_by_language"
            or q["model"] != "27b"
            or q["complete"]["n"] != size
            or q["seed"] in charts
        ):
            raise ValueError("Need two distinct, complete 27B ordered comparisons")
        k = q["seed"]
        for role, entry in (("original", x), ("feedback", y)):
            current = {
                f: v
                for f, v in entry[0].items()
                if f not in {"seed", "layouts", "dependencies"}
            }
            if stamps.setdefault(role, current) != current:
                raise ValueError("Controller or common software changed between seeds")
        overlap = known.intersection(x[0]["layouts"])
        if overlap:
            raise ValueError("Repeated layout digest between seeds")
        known.update(x[0]["layouts"])
        block = {
            f"{k}-{a['layout']:02d}": (a, b, i == j)
            for a, b, i, j in zip(x[1], y[1], x[2], y[2], strict=True)
        }
        row = describe(block)
        for key in ("counts", "left", "right", "difference_pp"):
            if row["complete"][key] != q["complete"][key]:
                raise ValueError("Within-seed comparison disagrees")
        registrations[str(k)] = dict(left=old, right=new, conditions=q["conditions"])
        charts[k] = row
        combined.update(block)
    if set(charts) != {1, 2}:
        raise ValueError("Require both seeds 1 and 2")
    return dict(
        conditions=registrations,
        profile={k: digest(v) for k, v in stamps.items()},
        seeds={str(k): r for k, r in sorted(charts.items())},
        pooled=describe(combined),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, default=REPORT)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--pair", action="append", nargs=2, required=True)
    parser.add_argument("--write", action="store_true")
    a = parser.parse_args()
    data = pool(collect(a.report, {n for pair in a.pair for n in pair}), a.pair)
    if a.write:
        with a.output.open("x") as f:
            json.dump(data, f, indent=2, allow_nan=False)
            f.write("\n")
    if data != read(a.output):
        raise ValueError("Additional paired diagnostics changed")
    for k, v in {**data["seeds"], "pooled": data["pooled"]}.items():
        print(
            k,
            v["complete"]["counts"],
            v["complete"]["difference_pp"],
            v["recovered_from"],
        )


if __name__ == "__main__":
    main()
