"""Verify measured, additional surface proposals before comparing native outcomes."""

from collections import Counter
from itertools import combinations
import math

from rua_dojo.protocol import ROOT
from rua_fusion.protocol import sources
from rua_intervention_report import run_report
from verify_rua_panel import check_joint, grade_menu, sliding
from verify_rua_surface import check_trace as surface_trace

REPORT = ROOT / "docs/agent-rua/dojo/surface/shade/native"


def labels(items):
    assert len(items) <= 12 and list(items) == [chr(65 + i) for i in range(len(items))]
    for v in items.values():
        assert 0.021 <= v["width"] <= 0.079 and v["width"] == v["height"]
        assert 0 <= v["residual"] <= 0.390001 and v["pixels"] > 0


def agree(a, b):
    assert math.dist(a["xy"], b["xy"]) <= 0.005
    assert abs(a["width"] - b["width"]) <= 0.004
    assert abs(math.remainder(a["yaw"] - b["yaw"], math.pi / 2)) <= math.radians(8)


def additional(original, visible, event):
    items = event["surfaces"]
    fresh = event["channels"]
    prior = event["previous"]
    for values in (original, visible, items):
        labels(values)
    assert list(items) == [*visible, *fresh, *prior]
    assert all(items[k] == v for k, v in visible.items())
    for key, group in fresh.items():
        channel = {v["source"] for v in group}
        assert (
            channel <= {"chroma", "luma", "gamma"} and len(group) == len(channel) >= 2
        )
        for candidate in group:
            assert 0.79 <= candidate["coverage"] <= 1
            labels({"A": candidate["candidate"]})
        for a, b in combinations(group, 2):
            agree(a["candidate"], b["candidate"])
        assert (
            items[key]
            == max(
                group,
                key=lambda v: 1 - v["candidate"]["residual"] + v["coverage"] * 0.36,
            )["candidate"]
        )
    used = set()
    for key, proof in prior.items():
        label = proof["original"]
        assert (
            label in original and label not in used and 0.79 <= proof["coverage"] <= 1
        )
        used.add(label)
        old, new = original[label], items[key]
        agree(old, new)
        d = [a - b for a, b in zip(old["color"], new["color"], strict=True)]
        assert len(d) == 3 and abs(sum(d)) <= 210 and max(d) - min(d) <= 57
    for key in (*fresh, *prior):
        a = items[key]
        for other, b in items.items():
            if key != other:
                assert math.dist(a["xy"], b["xy"]) >= 0.58 * (a["width"] + b["width"])
    return dict(visible=len(visible), channels=len(fresh), previous=len(prior))


def check_trace(rows):
    row = surface_trace(rows, fusion=True)
    events = [e for r in rows for e in r["events"]]
    before = [e for e in events if e["event"] == "before_park"]
    measured = [e for e in events if e["event"] == "initial"]
    merged = [e for e in events if e["event"] == "combined"]
    if row["selection"] not in ("H", "S"):
        assert not before and not merged
        return row
    assert len(merged) <= len(measured) <= len(before) == 1
    start = before[0]
    assert start["tick"] == 0 and (start["reason"] is None or not start["surfaces"])
    details = dict(visible=0, channels=0, previous=0)
    if merged:
        v, m = measured[0], merged[0]
        assert 0 < v["tick"] == m["tick"] and events.index(v) < events.index(m)
        assert not any(e["event"] == "decision" for e in events[: events.index(m)])
        details = additional(start["surfaces"], v["surfaces"], m)
    else:
        assert not any(e["event"] in ("decision", "program", "bind") for e in events)
    row["detail"].update(details)
    return row


def grade(data, root):
    result = grade_menu(
        data, root, "AgentFusion", "rua-fusion-1", sources, check_trace, "fusion"
    )
    details = [r["detail"] for r in result["rows"] if r["selection"] in ("H", "S")]
    result["all"]["targets"] = dict(Counter(str(r["count"]) for r in details))
    for key in (
        "program",
        "motion",
        "lifts",
        "released",
        "measured",
        "handoff",
        "seek",
        "visible",
        "channels",
        "previous",
    ):
        result["all"][key] = sum(r[key] for r in details)
    return result


if __name__ == "__main__":
    run_report(
        __doc__,
        REPORT,
        "episodes.jsonl.xz",
        "study.json",
        sliding.capture,
        grade,
        check_joint,
        (
            "n",
            "native",
            "selection",
            "targets",
            "program",
            "motion",
            "channels",
            "previous",
            "false_finish",
            "status",
        ),
    )
