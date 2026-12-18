"""Match identical stimuli, check actual outcomes and retain missing-event failures."""

import argparse
import csv
from math import dist

from report_rua_crossing import adjudicate
from report_rua_stage6 import ledger
from verify_rua_stage6 import REPORT, load

LABEL = "clarified-held-27b"
BASE = "crossing-held-27b"


def unchanged(prior, revised):
    a, b = (x["study"]["protocol"] for x in (prior, revised))
    for key in (
        "task",
        "task_hash",
        "seed",
        "gpu",
        "endpoint",
        "engine",
        "repos",
        "assets",
        "env",
        "control",
    ):
        assert a[key] == b[key], key
    assert a["layouts"] == b["layouts"][:20]
    assert len(set(b["layouts"])) == 30 and b["development_ids"] == list(range(20))
    assert a["intervention"]["words"] == b["intervention"]["words"][:20]
    assert a["intervention"]["trigger"] == b["intervention"]["trigger"]
    assert a["scoring"] == b["scoring"][:20]
    assert a["sources"].items() <= b["sources"].items()
    added = set(b["sources"]) - set(a["sources"])
    assert added and all(
        name.startswith(
            ("scripts/rua_clarified/", "scripts/rua_location/", "scripts/rua_phrasing/")
        )
        for name in added
    )


def outcome(i, source, result):
    from rua_six_audit.live import changed

    assert result["layout"] == i
    rows = source["policy"][i]
    *log, completion = source["client"][i]
    change = completion["change"]
    clock = result.get("midcourse") or {}
    events = [e for row in rows for e in row["events"]]
    replies = [e for e in events if e["event"] == "amendment"]
    assert len(replies) <= 1
    record = dict(
        layout=i,
        layout_sha256=source["study"]["protocol"]["layouts"][i],
        goal="/".join(result["key"]),
        words=result["words"],
        changed=int(bool(change)),
        complete_answer=int(bool(replies)),
        strict=int(result["passed"]),
        physical=int(result["physical"]),
        claimed=int(result["claim"]),
        reason=result["reason"],
        faults="|".join(map(str, result["violations"])),
    )
    if not change:
        assert not result["passed"] and not replies and not clock
        return record
    (tick,) = [m["seq"] for m in log if not m["valid"]]
    t0 = change["accepted"]
    after = [m for m in log if m["committed"] is not None and m["committed"] >= t0]
    old = [m["seq"] for m in after if not m["generation"]]
    assert old == clock.get("stale", result.get("stale"))
    moves = [
        m
        for m in after
        if m["generation"]
        and rows[m["seq"]]["phase"] != "hover"
        and changed(rows[m["seq"]])
    ]

    def delay(msg):
        return round((msg["committed"] - t0) / 1e6, 3)

    hold = (
        delay(after[0]) if after and rows[after[0]["seq"]]["phase"] == "hover" else None
    )
    motion = delay(moves[0]) if moves else None
    if clock:
        assert hold == clock["first_hold_ms"] and motion == clock["first_motion_ms"]
    record.update(
        trigger=tick,
        stale=len(old),
        committed=len(after),
        first_hold_ms=hold,
        first_motion_ms=motion,
        decision_ms=clock.get("decision_ms"),
        after_moves=len(moves),
        concurrent_heads=clock.get("unique_images"),
        press_after="|".join(str(p["after"]) for p in result.get("presses", ())),
        restore_mm=result.get("restore_mm"),
        extra_travel_mm=result.get("extra_travel_mm"),
    )
    poses = [m["scene"]["objects"] for m in log]
    seen = [e for e in events if e["event"] == "appearance" and e["tick"] > tick]
    lifted = [k for k, obj in enumerate(poses[tick]) if obj[2] - poses[0][k][2] > 0.030]
    record["airborne"] = len(lifted)
    if len(lifted) == 1:
        obj = lifted[0]
        current = poses[tick][obj]
        travelled = round(1000 * dist(current[:2], poses[0][obj][:2]), 4)
        record["travel_mm"] = travelled
        if "travel_mm" in result:
            assert result["travel_mm"] == travelled
        if seen:
            observations = [poses[e["tick"]][obj] for e in seen]
            drift = round(1000 * max(dist(current, point) for point in observations), 4)
            record.update(drift_mm=drift, least_patches=min(e["patches"] for e in seen))
            if "hover_mm" in result:
                assert drift == result["hover_mm"]
    if replies:
        receipt = replies[0]["receipt"]
        decision = replies[0]["change"]
        record.update(
            action=receipt["operation"]["text"],
            site=receipt["final"]["text"],
            agreement=adjudicate(receipt),
            deny_xy=receipt.get("no_planar_travel"),
            choice=decision["scope"] if decision else None,
            allow_press=int(decision["press"]) if decision else None,
        )
    return record


def matched(prior, revised):
    for a, b in zip(prior, revised[:20], strict=True):
        fields = ("layout", "layout_sha256", "goal", "words")
        assert all(a[k] == b[k] for k in fields)
        result = {k: a[k] for k in fields}
        result["change"] = b["strict"] - a["strict"]
        for k in (
            "changed",
            "strict",
            "physical",
            "action",
            "site",
            "choice",
            "allow_press",
            "first_motion_ms",
            "reason",
            "faults",
        ):
            result["prior_" + k] = a.get(k)
            result["revised_" + k] = b.get(k)
        yield result


def language():
    """Re-adjudicate the previously recorded text output with the path veto only."""
    from rua_clarified.readback import permission, requires_fixed_xy
    from rua_location.reading import revised_veto

    with (REPORT / "location.csv").open() as f:
        original = list(csv.DictReader(f))
    assert len(original) == 55
    for row in original:
        words, goal = row["words"], row["goal"]
        expected = (
            None if goal == "reject" else dict(scope=goal, press=row["tap"] == "end")
        )
        pair = dict(
            visual=dict(text="held"),
            operation=dict(text=row["corrected"]),
            final=dict(text=row["site"]),
        )
        a = revised_veto(pair, words)
        b = permission(pair, words)
        if a != b:
            assert b is None and requires_fixed_xy(words)
        yield dict(
            case=row["case"],
            words=words,
            expected=goal,
            expected_tap=row["tap"],
            prior=row["current_local"],
            veto_condition=int(requires_fixed_xy(words)),
            changed=int(a != b),
            correct=int(b == expected),
            approved=(b or {}).get("scope"),
            tap=(b or {}).get("press"),
        )


def check_interpretations(data, scores):
    from rua_clarified.readback import permission, requires_fixed_xy

    for i, score in enumerate(scores):
        for row in data["policy"][i]:
            for e in row["events"]:
                if e["event"] == "amendment":
                    receipt = e["receipt"]
                    assert receipt["no_planar_travel"] == requires_fixed_xy(
                        score["words"]
                    )
                    assert (
                        permission(receipt, score["words"])
                        == e["change"]
                        == score["amended"]
                    )


def main(args):
    if args.language_only:
        ledger("language-paths.csv", list(language()), args.write)
        return
    old, base_scores = load(BASE)
    new, scores = load(LABEL)
    unchanged(old, new)
    prior = [outcome(i, old, r) for i, r in enumerate(base_scores)]
    later = [outcome(i, new, r) for i, r in enumerate(scores)]
    if args.validate_words:
        check_interpretations(new, scores)
        ledger("language-paths.csv", list(language()), args.write)
    ledger("clarified.csv", later, args.write)
    ledger("clarified-pairs.csv", list(matched(prior, later)), args.write)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--language-only", action="store_true")
    parser.add_argument("--validate-words", action="store_true")
    parser.add_argument("--write", action="store_true")
    main(parser.parse_args())
