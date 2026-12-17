"""Audit a complete, ordered set of independent physical comparisons."""

from itertools import combinations

from rua_band.controller_impl import TICKS
from rua_band.judge import score
from verify_rua_transfer import digest

from .menu import MODES

COUNTS = (
    "native",
    "strict",
    "wrong",
    "false_confirmation",
    "moved",
    "initially",
    "shown",
    "attempted",
    "used",
    "near",
    "inclined",
    "stable",
)


def evaluate(episode, entry, exposure, allowed):
    arm = episode["arm"]
    public = episode["public"]
    trace = episode["controls"]
    turns = public["policy"]["turns"]
    views = public["views"]
    raw = public["requests"]
    if (
        arm not in MODES
        or not 10 <= len(trace) <= 520
        or len(trace) != 10 + public["ticks"]
        or public["policy"]["instruction"] != entry["language"]
        or not 1 <= len(turns) <= 2
        or len(turns) != len(views)
        or not raw
        or digest(views[0]["view"]) != exposure
        or len(trace) < 10 + TICKS
        or any(len(t["holds"]) != TICKS for t in turns)
        or sum(t["phase"] in ("select", "infer") for t in trace) != TICKS * len(raw)
        or [r["step"] for r in episode["judge"]] != list(range(len(trace) + 1))
        or [r["step"] for r in trace] != list(range(1, len(trace) + 1))
    ):
        raise ValueError("Different observations, decision interval or action budget")
    mapped = dict(public, views=[dict(v, extra=v["shown"]) for v in views])
    result = score(dict(episode, public=mapped), allowed)
    types = []
    moved = []
    for view, turn in zip(views, turns, strict=True):
        if view["shown"] and (arm != "slope" or not view["view"]["options"]["tilted"]):
            raise ValueError("Unexpected sloped target")
        outcome = turn["outcome"]
        for segment in outcome.get("segments", []):
            kind = segment.get("method")
            if kind not in ("near", "inclined"):
                continue
            option = "flat" if kind == "near" else "tilted"
            if (
                arm == "desk"
                or (kind == "inclined" and not view["shown"])
                or segment["command"][1:] not in view["view"]["options"][option]
                or "".join(segment["refs"]) not in outcome["survey"]["options"][option]
                or segment["step"] != turn["step"] + TICKS
                or segment["step"] != outcome["survey"]["step"]
            ):
                raise ValueError("Transfer without a compatible fresh measurement")
            types.append(kind)
            if segment["marks"]:
                moved.append(kind)
            if outcome["status"] == "verified":
                proof = segment["evidence"]
                if (
                    not proof["confirmed"]
                    or not proof["stable"]
                    or not all(proof[k]["confirmed"] for k in ("first", "last"))
                    or segment["observation"] > len(trace)
                ):
                    raise ValueError("Missing post-release evidence")
    result.update(
        attempted=bool(types),
        used=bool(moved),
        near="near" in moved,
        inclined="inclined" in moved,
    )
    return result


def summarize(rows):
    totals = {
        arm: {k: sum(int(r[arm][k]) for r in rows) for k in COUNTS} for arm in MODES
    }
    shifts = {}
    for a, b in combinations(MODES, 2):
        shifts[b + "-vs-" + a] = {
            f: {
                label: [r["index"] for r in rows if int(r[b][f]) - int(r[a][f]) == d]
                for label, d in (("add", 1), ("lose", -1))
            }
            for f in ("native", "strict", "wrong", "false_confirmation", "moved")
        }
    return dict(n=len(rows), totals=totals, differences=shifts, rows=rows)
