"""The private LIBERO scorer is invoked after decisions and movement."""

from rua_band.controller_impl import TICKS
from rua_band.judge import score
from .bindings import ARMS, decision


def evaluate(episode, entry, allowed):
    public = episode["public"]
    policy = public["policy"]
    controls = episode["controls"]
    raw = public["requests"]
    if (
        not 10 <= len(controls) <= 520
        or len(controls) != 10 + public["ticks"]
        or policy["instruction"] != entry["language"]
        or not 1 <= len(policy["turns"]) <= 2
        or len(policy["turns"]) != len(public["views"])
        or sum(t["phase"] in ("select", "infer") for t in controls) != len(raw) * TICKS
        or [r["step"] for r in episode["judge"]] != list(range(len(controls) + 1))
        or [r["step"] for r in controls] != list(range(1, len(controls) + 1))
    ):
        raise ValueError("Different exposure, interval or action budget")
    changed = moved = prevented = disagree = shown = False
    for t in policy["turns"]:
        if len(t["holds"]) != TICKS:
            raise ValueError("Unequal menu hold time")
        check = t.get("roles")
        if not check:
            continue
        shown = True
        chosen = decision(episode["arm"], check["initial"], check["revised"])
        if chosen != check["chosen"] or chosen != t["code"]:
            raise ValueError("Wrong plan dispatched")
        if chosen is None and (t["moved"] or t["tool"] != "X" or t["steps"]):
            raise ValueError("Moved after refusal")
        if check["selected"] is not None:
            e = check["evidence"]
            if e["step"] != t["step"] + 2 * TICKS:
                raise ValueError("Stale binding")
        disagree |= check["initial"] != check["revised"]
        prevented |= chosen is None
        if chosen and chosen != check["initial"]:
            changed = True
            moved |= t["moved"]
    return dict(
        **score(episode, allowed),
        asked=shown,
        disagree=disagree,
        veto=prevented,
        changed=changed,
        changed_motion=moved,
        questions=len(raw),
    )


def summarize(rows):
    fields = [
        "native",
        "strict",
        "wrong",
        "false_confirmation",
        "moved",
        "asked",
        "disagree",
        "veto",
        "changed",
        "changed_motion",
        "questions",
        "initially",
    ]
    stats = {k: {f: sum(int(row[k][f]) for row in rows) for f in fields} for k in ARMS}
    shifts = {}
    for k in ARMS[1:]:
        shifts[k] = {
            f: {
                label: [
                    row["task"]
                    for row in rows
                    if int(row[k][f]) - int(row["direct"][f]) == d
                ]
                for label, d in [("add", 1), ("lose", -1)]
            }
            for f in ("strict", "wrong", "false_confirmation", "native", "moved")
        }
    return dict(n=len(rows), totals=stats, differences=shifts, rows=rows)
