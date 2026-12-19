"""Recompute the descriptive Stage 6 audit. Never read this from a policy."""

from __future__ import annotations

import json
from collections import Counter
from statistics import median

from prepare import STAGE, rows

# Manual coding of *recorded terminal messages*, not a causal attribution.
REASONS = {
    "grounding": (
        "Malformed grounding response",
        "Model abstained",
        "No unique unordered cardinality",
        "Set membership was not confirmed",
    ),
    "contour": (
        "Unverified opposing boundaries",
        "No sparse contour proposal",
        "No current contour with matching appearance",
    ),
    "confirmation": (
        "Unverified edge relative to gripper",
        "No matched movement in the wrist image",
        "Unverified object relative to gripper",
        "Landing surface occluded",
    ),
    "motion": (
        "Vertical motion timeout on lower",
        "Joint settling timeout on approach",
    ),
    "drift": ("Cumulative displacement of the assembly",),
}
LANDING = ("held_return", "held_single", "held_exchange")


def subset(batch):
    return [sum(int(r["strict"]) for r in batch), len(batch)]


def revised(records):
    return {
        k: subset([r for r in records if r["kind"] == k])
        for k in (*LANDING, "held_hold", "held_reject")
    }


def audit():
    data = rows(STAGE / "episodes.csv")

    def key(r):
        return f"{r['group']}.{int(r['layout'])}"

    native = [r for r in data if r["kind"] == "native"]
    stacks = [r for r in native if r["task"] in ("stack_blocks", "stack_blocks_random")]
    fresh = [r for r in stacks if r["seen"] == "0"]
    failed = [r for r in fresh if r["native"] == "0"]
    if len({r["layout_sha256"] for r in fresh}) != len(fresh):
        raise ValueError("Repeated layout in first-exposure records")
    if any(r["task"] != "general_pickup" for r in native if r not in stacks):
        raise ValueError("Check the task scope for new batches")
    failures = {
        k: [key(r) for r in failed if r["reason"] in reasons]
        for k, reasons in REASONS.items()
    }
    if Counter(run for group in failures.values() for run in group) != Counter(
        map(key, failed)
    ):
        raise ValueError("Review the failure coding")

    def batch(label):
        return sorted(
            (r for r in data if r["group"] == label), key=lambda r: int(r["layout"])
        )

    old = batch("crossing-held-27b")
    current = batch("clarified-held-27b")
    pairs = rows(STAGE / "clarified-pairs.csv")
    changed = [
        r for r in pairs if r["prior_strict"] == "0" and r["revised_strict"] == "1"
    ]
    for a, b, pair in zip(old, current[:20], pairs, strict=True):
        fields = ("layout_sha256", "layout", "seed", "words", "kind", "requirement")
        if any(a[k] != b[k] for k in fields):
            raise ValueError("Unmatched mid-carry pair")
        if (
            any(pair[k] != a[k] for k in ("layout_sha256", "layout", "words"))
            or pair["goal"] != a["requirement"]
            or pair["prior_strict"] != a["strict"]
            or pair["revised_strict"] != b["strict"]
        ):
            raise ValueError("Paired readbacks disagree with the episode ledger")
        pair.update(before=key(a), after=key(b))
    # This ledger recovers the first hold from committed actions even when
    # observation failed before the model returned a full amendment.
    timings = rows(STAGE / "clarified.csv")
    delays = {}
    for name in ("first_hold_ms", "decision_ms", "first_motion_ms"):
        observed = [float(r[name]) for r in timings if r[name]]
        delays[name] = {"n": len(observed), "median": round(median(observed), 3)}
    return {
        "stage6": {
            "n": len(data),
            "groups": len({r["group"] for r in data}),
            "distinct_layouts": len({r["layout_sha256"] for r in data}),
            "special": len(data) - len(native),
            "open": len(native) - len(stacks),
            "core": len(stacks),
            "first": len(fresh),
            "first_failed": len(failed),
            "unverified_first_placement": sum(
                int(r["verified_placements"]) == 0 for r in failed
            ),
            "partial_placements": dict(
                Counter(r["verified_placements"] for r in failed)
            ),
        },
        "failure_groups": failures,
        "paired_before": revised(old),
        "paired_after": revised(current[:20]),
        "pairs": pairs,
        "new_layouts": revised(current[20:]),
        "improved": len(changed),
        "improved_unique_wordings": len({r["words"] for r in changed}),
        "identical_readbacks_when_improved": sum(
            r["prior_action"] == r["revised_action"]
            and r["prior_site"] == r["revised_site"]
            for r in changed
        ),
        "clarified_stale": sum(int(r["stale"]) for r in timings),
        "timings": delays,
    }


if __name__ == "__main__":
    print(json.dumps(audit(), ensure_ascii=False, indent=2))
