"""Trace paired menu changes back to the point at which execution stopped."""

import argparse
from collections import Counter, defaultdict
from pathlib import Path

from compare_rua_unified import base, gather, paired
from report_rua_progress import outcome_counts, phase
from rua_runs import store
from verify_rua_stream import stats


def departure(row):
    """Failures before motion include non-X invalid selections and local checks."""
    if row["native"]:
        return "strict" if row["complete"] else "native_only"
    return "before" if not row["moved"] else phase(row)


def cost(rows):
    result = base.aggregate(rows)
    keys = (
        "n",
        "pilot",
        "native",
        "stable",
        "complete",
        "moved",
        "confirmed",
        "wrong_motion",
        "false_confirmation",
        "revised",
        "recovered",
        "requests",
        "input_tokens",
        "output_tokens",
        "steps",
        "holds",
        "by_280",
        "first_tool_ms",
        "first_action_ms",
        "elapsed_ms",
    )
    return {key: result[key] for key in keys} | dict(
        stages=dict(outcome_counts(rows)),
        explicit_stops=sum(r["text"][-1] == "X" for r in rows),
        abstained=sum(r["status"] == "abstained" for r in rows),
    )


def transitions(left, right):
    if not left or left.keys() != right.keys():
        raise ValueError("Expected matched menu trials")
    stages = defaultdict(Counter)
    before = []
    regained = []
    first = []
    for key in sorted(left):
        a, b = left[key], right[key]
        assert a["language"] == b["language"] and a["pilot"] == b["pilot"]
        source, target = map(departure, (a, b))
        stages[source][target] += 1
        if source == "before":
            before.append(
                dict(
                    case=list(key),
                    old=phase(a),
                    now=phase(b),
                    wrong=b["wrong_motion"],
                    false=b["false_confirmation"],
                )
            )
        if source != "strict" and target == "strict":
            regained.append(list(key))
        if a["moved"] and b["moved"]:
            assert min(a["first_action_ms"], b["first_action_ms"]) >= 0
            first.append((a["first_action_ms"], b["first_action_ms"]))
    counts = {k: dict(v) for k, v in stages.items()}
    assert sum(sum(t.values()) for t in counts.values()) == len(left)
    return dict(
        matrix=counts,
        before=before,
        gains=regained,
        common_first_action_ms=dict(
            original=stats(a for a, _ in first),
            measured=stats(b for _, b in first),
            paired_change=stats(b - a for a, b in first),
        ),
    )


def panel(left, right, existing):
    stats = transitions(left, right)
    a, b = cost(list(left.values())), cost(list(right.values()))
    assert paired(left, right) == existing
    assert stats["gains"] == existing["complete"]["changes"]["gained"]
    assert len(stats["before"]) == a["stages"]["before"]
    for metric in ("native", "complete", "wrong_motion", "false_confirmation"):
        assert a[metric] == existing[metric]["left"]
        assert b[metric] == existing[metric]["right"]
    return dict(original=a, measured=b, transitions=stats)


def evaluate(first, desk):
    registry = {}
    ref = gather(first, registry, "unified")
    alt = gather(desk, registry, "desk")
    # Both adapters wrap the exact same control, estimation and simulation code.
    original = registry["unified"]["sources"]
    measured = registry["desk"]["sources"]
    assert all(measured[p] == h for p, h in original.items())
    scores = base.read(desk / "paired.json")
    results = {}
    for model, split in sorted(alt):
        left, right = [arm[model, split] for arm in (ref, alt)]
        name = f"{split}-{model}-to-desk"
        assert len(left) == len(right) == (67 if split == "transfer" else 200)
        results[name] = {}
        for group, existing in scores[name].items():
            if group == "all":
                keep = set(left)
            elif group == "excluding_development":
                keep = {k for k in left if not left[k]["pilot"]}
            else:
                assert group in base.SMALL
                keep = {k for k in left if k[0] == group}
            results[name][group] = panel(
                {k: left[k] for k in sorted(keep)},
                {k: right[k] for k in sorted(keep)},
                existing,
            )
        assert "all" in results[name]
        if split.startswith("mixed"):
            assert set(base.SMALL) <= results[name].keys()
    assert results and results.keys() == scores.keys()
    return results


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--first", type=Path, default=base.REPORT)
    ap.add_argument("--desk", type=Path, default=base.REPORT / "desk")
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()
    results = evaluate(args.first, args.desk)
    output = args.desk / "transitions.json"
    if args.write:
        store(output, results)
    assert results == base.read(output)
    for name, groups in results.items():
        table = groups["all"]
        print(name, table["transitions"]["matrix"])


if __name__ == "__main__":
    main()
