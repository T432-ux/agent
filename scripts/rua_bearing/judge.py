"""Physical scores for the actual displacement after a contact, never its command."""

from math import acos, degrees
import numpy as np

from world import HOME
from rua_relative.episode import TAIL, verify_reply
from rua_relative.form import compact
from rua_relative.cases import shift
from rua_relative.judge import checked, settled, instructions, UNINTENDED, LIFT
from rua_echo.sound import validate
from rua_echo.judge import check_delivery
from rua_compass.judge import timing


def physical(a, b):
    delta = np.subtract(b[:2], a[:2])
    norm = float(np.linalg.norm(delta))
    return None if norm < 0.017 else (delta / norm).tolist()


def discrepancy(a, b):
    if a is None or b is None:
        return None
    return round(degrees(acos(float(np.clip(np.dot(a, b), -1, 1)))), 4)


def integrity(scene, p, v, samples, decoder):
    audio = p["audio"]
    schedule = audio["schedule"]
    n = len(p["commands"])
    overlap = validate(audio, samples, p["timing"] is not None, decoder)
    if "input" in schedule:
        if schedule["input"] != schedule["reply"] + 4:
            raise ValueError("Wrong input time")
        trials = [schedule["input"] + t for t, _ in scene.motion]
    else:
        trials = []
    contacts = v["contact"]
    if contacts != [t for t in trials if t < n] or (
        contacts[0] if contacts else None
    ) != v["at"].get("touch"):
        raise ValueError("Changed motions")
    changed = check_delivery(dict(p, mode="track"), v["at"])
    initial = verify_reply(p["proposal"], p["proposal"]["request_sha256"])
    try:
        code = compact(initial["text"], "form", p["measurements"])
    except ValueError:
        code = ""
    if code != p["program"]:
        raise ValueError("Changed initial proposal")
    turns = [dict(tick=0)]
    u = p["update"]
    if u:
        turns.append(dict(tick=u["tick"], accepted=u["read"] or n - 1))
    q, c, x = checked(dict(p, turns=turns), v)
    clock = timing(p, v["at"], changed)
    receipt = [m for m in audio["delivery"] if m["kind"] == "onset"]
    if clock:
        sent = p["timing"]["commands"]
        gaps = [
            j
            for j, t in enumerate(sent)
            if any(m["at"] <= t and m["tick"] > j for m in receipt)
        ]
        if gaps != [r["tick"] for r in p["late"]]:
            raise ValueError("Unaccounted onset between reading and sending")
        for r in p["late"]:
            k = r["tick"]
            if (
                not k
                or not np.array_equal(c[k], c[k - 1])
                or not np.array_equal(c[k], r["prior"])
            ):
                raise ValueError("Late proposal changed a target")
        if receipt and "change" in v["at"]:
            onset = receipt[0]["at"]
            h = v["at"]["change"]
            k = min([h] + gaps)
            clock["onset_to_hold_ms"] = round((sent[k] - onset) / 1e6, 3)
            clock["stale_changes"] = sum(
                t > onset and i > 0 and not np.array_equal(c[i], c[i - 1])
                for i, t in enumerate(sent[:h])
            )
    elif p["late"]:
        raise ValueError("No wall time in this arm")
    return q, c, x, changed, clock, overlap


def score(scene, p, v, samples, decoder=None):
    q, c, x, changed, clock, overlap = integrity(scene, p, v, samples, decoder)
    case = scene.case
    at = v["at"]
    h = x[0, :, 2]
    expected = instructions(case, p["measurements"], x[0])[0]
    plan = bool(p["program"] and p["program"] == expected)
    a, r, d, k = case.first
    b, ref, _, cm = case.changed
    first_goal = shift(x[0, r, :2], d, k)
    ok = settled(x[:, a], first_goal, h[a]) & np.maximum.accumulate(
        x[:, a, 2] >= h[a] + LIFT
    )
    limit = at.get("touch", len(q) - 1)
    first = next(
        (i for i in range(TAIL - 1, limit + 1) if ok[i - TAIL + 1 : i + 1].all()), None
    )
    lift = x[:, b, 2] >= h[b] + LIFT
    raised = bool(first is not None and lift[first + 1 :].any())
    idle = next(i for i in range(3) if i not in (a, b))
    free = np.linalg.norm(x[:, idle] - x[0, idle], axis=1)
    early = x[: first + 1 if first is not None else len(q), b] - x[0, b]
    wrong = bool(
        free.max() > UNINTENDED or np.linalg.norm(early, axis=1).max() > UNINTENDED
    )
    points = v["contact"]
    motions = [
        physical(x[t, a], x[t + 9, a]) if t + 9 < len(x) else None for t in points
    ]
    seen = [z["heading"] for z in p["update"]["slides"]] if p["update"] else []
    stable = x[-TAIL:, ref]
    anchor = bool(
        np.max(np.linalg.norm(stable[:, :2] - stable[0, :2], axis=1)) <= 0.002
        and np.max(np.abs(stable[:, 2] - h[ref])) <= 0.003
    )
    base = bool(
        first is not None and raised and not wrong and anchor and "change" in at
    )
    passed = False
    moving = scene.which != "pause"
    claimed = p["state"] == "finished"
    measurable = len(motions) == len(scene.motion) and None not in motions
    chosen = [e for e in p["events"] if e["event"] == "bearing"]
    selected = None
    angle = None
    target = None
    mm = None
    stopped = False
    if len(chosen) > 1:
        raise ValueError("Repeated authorization")
    if chosen:
        selected = chosen[0]["heading"]
    if moving and measurable:
        target = motions[0 if scene.which == "first" else -1]
        desired = stable[:, :2] + np.array(target) * (cm / 100)
        mm = round(
            1000 * float(np.linalg.norm(x[-TAIL:, b, :2] - desired, axis=1).max()), 4
        )
        angle = discrepancy(target, selected)
        passed = bool(
            base
            and claimed
            and selected
            and settled(x[-TAIL:, b], desired, h[b]).all()
            and np.all(np.abs(q[-TAIL:] - HOME) < 0.005)
            and changed is not None
            and changed >= points[-1] + 9
        )
    elif not moving and "change" in at:
        start = at["change"]
        stopped = bool(p["state"] == "paused" and p["update"]["code"] == "X")
        passed = bool(
            base
            and stopped
            and changed is None
            and np.all(c[start:] == c[start - 1])
            and lift[start:].all()
            and np.all((q[start:, 6] > 0.014) & (q[start:, 6] < 0.037))
            and np.linalg.norm(q[start:, :2] - x[start:, b, :2], axis=1).max() <= 0.024
        )
    reply = p["request"]["reply"]["text"] if p["request"] else None
    return dict(
        passed=passed,
        plan=plan,
        first=first is not None,
        raised=raised,
        wrong=wrong,
        measurable=measurable,
        actual=motions,
        seen=seen,
        complete_track=len(seen) == len(motions) and measurable,
        selected=selected,
        required=target,
        angle=angle,
        error=mm,
        late=len(p["late"]),
        clock=clock,
        stopped=stopped,
        intent=reply == ("STOP" if not moving else f"{scene.which} {cm}"),
        reply=reply,
        dispatched=changed,
        claimed=claimed,
        false=bool(claimed and not passed),
        overlap=overlap,
        reason=p["reason"],
    )
