"""Audit both transfers, checks after the first, and persistence at the end."""

from math import dist
from itertools import combinations

from rua_incline.audit import evaluate as measure
from .motion import MODES


def evaluate(row, identity, exposure, allowed):
    arm = row["arm"]
    # Use the baseline menu audit, including the absence of sloped surfaces.
    counts = measure(dict(row, arm="desk"), identity, exposure, allowed)
    for name in ("attempted", "used", "near", "inclined", "shown"):
        if counts.pop(name):
            raise ValueError("Unexpected menu or delivery mode")
    turns = row["public"]["policy"]["turns"]
    paired = reserved = first = second = feedback = False
    shift = None
    for t in turns:
        end = t["outcome"]
        paired |= end.get("shared", False)
        separate = [s for s in end.get("segments", []) if s.get("method") == "separate"]
        if "reservation" not in end:
            if separate:
                raise ValueError("Moved without a reservation")
            continue
        if arm == "center" or not end.get("shared"):
            raise ValueError("Unexpected reservation")
        reserved = True
        plan = end["reservation"]
        sites = plan["sites"]
        if (
            abs(dist(*sites) - plan["gap"]) > 1e-7
            or plan["gap"] < sum(plan["radii"]) + 0.010
        ):
            raise ValueError("Insufficiently separated sites")
        for i, s in enumerate(separate):
            if s["command"] != end["program"][i]:
                raise ValueError("Unexpected order")
            if not i and "receiver" in s and s["receiver"]["xy"] != sites[0]:
                raise ValueError("First target changed")
            if i == 1 and separate[0]["observation"] != s["step"]:
                raise ValueError("Stale feedback")
            if i == 1 and "receiver" in s:
                feedback = "available" in s
                if feedback != (arm == "watch"):
                    raise ValueError("Different response to feedback")
                goal = s["available"]["xy"] if feedback else sites[1]
                if s["receiver"]["xy"] != goal:
                    raise ValueError("Different destination")
                shift = 1000 * dist(goal, sites[1])
            if s.get("tops"):
                if not s["evidence"]["confirmed"] or len(s["tops"]) != i + 1:
                    raise ValueError("Missing transfer proof")
                if i == 0:
                    first = True
                if i == 1:
                    second = True
        if end["status"] == "verified":
            final = end["final"]
            if (
                not first
                or not second
                or len(final["tops"]) != 2
                or max(final["motions"]) > 0.004
                or final["separation"] < sum(plan["radii"]) + 0.003
                or final["step"] != len(row["controls"])
                or final["step"] != separate[1]["observation"] + 6
            ):
                raise ValueError("Missing persistent evidence for both transfers")
    return dict(
        counts,
        paired=paired,
        reserved=reserved,
        first=first,
        second=second,
        feedback=feedback,
        shift_mm=shift,
        adjusted=shift is not None and shift > 0.01,
    )


def summarize(rows):
    counts = (
        "native",
        "strict",
        "wrong",
        "false_confirmation",
        "moved",
        "initially",
        "paired",
        "reserved",
        "first",
        "second",
        "feedback",
        "adjusted",
    )
    totals = {k: {v: sum(int(r[k][v]) for r in rows) for v in counts} for k in MODES}
    paired = {}
    for a, b in combinations(MODES, 2):
        paired[b + "-vs-" + a] = {
            key: {
                label: [
                    r["index"] for r in rows if int(r[b][key]) - int(r[a][key]) == d
                ]
                for label, d in (("add", 1), ("lose", -1))
            }
            for key in ("native", "strict", "wrong", "false_confirmation")
        }
    return dict(n=len(rows), totals=totals, differences=paired, rows=rows)
