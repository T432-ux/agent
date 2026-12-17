"""Audit frame-local action programs, each low and high reading and native results."""

from collections import Counter
import math
import re
from rua_dojo.protocol import PINS, REV, files, ROOT
from rua_intervention_report import run_report
from rua_revision import checkpoint
from rua_tap.protocol import sources
from rua_pulse.protocol import sources as pulse_sources
from rua_pulse.limits import bound, demand, sense, visible_release
from verify_rua_glide import capture, replay, check_trace as other
from rua_delayed_audit import validate_motion
from verify_rua_dojo import (
    check_placement,
    check_result,
    check_resume,
)
from verify_rua_stream import ms, stats


def height(row, side):
    """Project the measured quaternion onto vertical, independently of IK."""
    _, _, z, w, x, y, a = row["state"][side + "_ee_pose"]
    return (
        z
        + 0.145 * 2 * (x * a - w * y) / (w * w + x * x + y * y + a * a)
        - 0.765
        - 0.01257
    )


def validate_rollout(rows):
    events = validate_motion(rows)
    assert (
        events[0]["event"] == "keys" and sum(e["event"] == "keys" for e in events) == 1
    )
    return events


def cycle_order(plan):
    for i, (k, n) in enumerate(plan):
        yield "bind", k, i
        for j in range(n):
            yield "bottom", k, j
            yield "released", k, j
        yield "restored", k, i


def check_trace(rows, *, pulse=False):
    events = validate_rollout(rows)
    menu = events[0]
    req = menu["response"]
    instruction = rows[0]["instruction"]
    assert (
        rows[0]["started"]
        <= req["sent"]
        <= req["first"]
        <= req["end"]
        <= rows[0]["decided"]
    )
    assert 0 < req["output_tokens"] <= 34 and req["input_tokens"] > 0
    assert all(
        re.fullmatch(r"[a-f0-9]{64}", req[x])
        for x in ("request_sha256", "image_sha256")
    )
    text = req["text"]
    review = req.get("review")
    if pulse and "proposal" in req:
        assert review and review["text"] in ("Y", "N")
        assert re.fullmatch("[a-f0-9]{64}", review["request_sha256"])
        assert (
            req["end"]
            <= review["sent"]
            <= review["first"]
            <= review["end"]
            <= rows[0]["decided"]
        )
        assert review["input_tokens"] > 0 and 0 < review["output_tokens"] <= 3
        assert req["proposal"] == "M" or re.fullmatch(
            "[A-J][1-9](?: [A-J][1-9]){0,7}", req["proposal"]
        )
        assert text == (req["proposal"] if review["text"] == "Y" else "X")
    else:
        assert "proposal" not in req and review is None and (not pulse or text == "X")
    caps = menu["items"]
    assert set(caps) == set("ABCDEFGHIJ"[: len(caps)])
    for p in caps.values():
        assert (
            len(p["xy"]) == 2
            and 0.026 <= p["diameter"] <= 0.097
            and 0 <= p["fit"] <= 0.095
        )
    assert text in ("M", "X") or re.fullmatch("[A-J][1-9](?: [A-J][1-9]){0,7}", text)
    status = rows[-1]["terminal"] or "environment_end"
    reasons = [e["reason"] for e in events if e["event"] == "reason"]
    if status == "stopped":
        assert reasons
    answer = dict(
        instruction=instruction,
        program=text,
        keys=list(caps),
        status=status,
        steps=sum(r["action"] is not None for r in rows),
        reason=reasons[-1] if reasons else None,
        model_ms=ms((review or req)["end"] - req["sent"]),
        **(
            dict(
                proposed=req.get("proposal", text),
                scope=review["text"] if review else None,
                review_ms=ms(review["end"] - review["sent"]) if review else None,
                seen_releases=0,
            )
            if pulse
            else {}
        ),
        input_sha=req["image_sha256"],
        claim=status == "finished",
        ordered=None,
        presses=0,
        loaded=0,
        released=0,
        restored=0,
        bottom_mm=[],
        cycle_steps=[],
    )
    if text == "M":
        delegated = [{**rows[0], "events": rows[0]["events"][1:]}, *rows[1:]]
        answer["delegated"] = other(delegated, steer=True)
        return answer
    if text == "X":
        assert status == "stopped" and answer["steps"] == 0
        return answer
    plan = [[t[0], int(t[1])] for t in text.split()]
    count = sum(n for _, n in plan)
    answer["ordered"] = count
    if count > 24 or not all(k in caps for k, n in plan):
        assert status == "stopped" and not answer["steps"]
        return answer
    schedule = [e["groups"] for e in events if e["event"] == "schedule"]
    if not schedule:
        assert status == "stopped" and not answer["steps"]
        return answer
    assert schedule == [plan]
    order = list(cycle_order(plan))
    steps = [
        e for e in events if e["event"] in ("bind", "bottom", "released", "restored")
    ]
    assert len(steps) <= len(order)
    seq = [(e["event"], e["key"], e.get("group", e.get("rep"))) for e in steps]
    assert seq == order[: len(steps)]
    side = None
    history = {}
    good = True
    for e in steps:
        assert good
        t = e["tick"]
        k = e["key"]
        assert e["rim"]["status"] in ("hidden", "visible") and e["rim"]["pixels"] >= 0
        if e["event"] in ("bind", "restored"):
            new = e["cap"]
            assert math.dist(caps[k]["xy"], new["xy"]) < 0.03601
            if e["event"] == "bind":
                side = e["side"]
                assert side in ("left", "right")
            else:
                answer["restored"] += 1
            continue
        assert side == e["side"]
        if e["event"] == "bottom":
            trace = e["path"]
            assert 2 <= len(trace) <= (27 if pulse else 15) and t >= len(trace)
            h = history.setdefault(k, [])
            limit = bound(h) if pulse else 0.007
            if pulse:
                assert e["minimum"] == limit
            z = height(rows[t - len(trace)], side)
            idle = 0
            for j, (cmd, obs) in enumerate(trace, t - len(trace)):
                assert rows[j]["phase"] == "press" and rows[j]["action"]
                expect = demand(z, limit, idle) if pulse else max(0.007, z - 0.008)
                assert math.isclose(cmd, expect, abs_tol=1e-8)
                assert math.isclose(obs, height(rows[j + 1], side), abs_tol=1e-8)
                assert idle < 2
                if pulse:
                    assert (
                        0 <= rows[j + 1]["state"][side + "_ee_joint_state"][0] <= 1
                        and obs - z <= 0.005
                    )
                    settled, contact = sense(z, cmd, obs, limit)
                else:
                    settled = z - obs < 0.0015 and (obs - cmd > 0.003 or cmd == 0.007)
                    contact = obs - 0.007 > 0.003 and obs - cmd > 0.003
                idle = idle + 1 if settled else 0
                z = obs
            assert idle == 2 and e["contact"] is contact
            bottom = e["rim"]
            answer["presses"] += 1
            answer["loaded"] += e["contact"]
            answer["bottom_mm"].append(round(z * 1000, 3))
            pressed = t - len(trace)
        elif e["event"] == "released":
            assert abs(e["height"] - 0.064) < 0.002501
            assert math.isclose(e["height"], height(rows[t], side), abs_tol=1e-8)
            answer["released"] += 1
            answer["cycle_steps"].append(t - pressed)
            if pulse:
                visible = visible_release(bottom, e["rim"])
                assert e["visible"] is visible
                answer["seen_releases"] += visible
                good = contact and visible and z < 0.056 and e["height"] - z >= 0.008
                if good:
                    h.append(z)
    if answer["claim"]:
        assert good and seq == order and events[-1]["event"] == "program_returned"
        assert answer["loaded"] == answer["released"] == count
        for arm in ("left", "right"):
            ch = arm + "_arm_joint_state"
            assert (
                max(
                    abs(q - p)
                    for q, p in zip(
                        rows[0]["state"][ch], rows[-1]["state"][ch], strict=True
                    )
                )
                <= 0.035
            )
            assert rows[-1]["state"][arm + "_ee_joint_state"][0] >= 0.95
    return answer


def totals(rows):
    return dict(
        n=len(rows),
        native=sum(r["native"] for r in rows),
        claims=sum(r["claim"] for r in rows),
        false_finish=sum(r["claim"] and not r["native"] for r in rows),
        pressed=sum(r["presses"] for r in rows),
        loaded=sum(r["loaded"] for r in rows),
        released=sum(r["released"] for r in rows),
        status=dict(Counter(r["status"] for r in rows)),
        model_ms=stats(r["model_ms"] for r in rows),
        bottom_mm=stats(z for r in rows for z in r["bottom_mm"]),
        cycle_steps=stats(s for r in rows for s in r["cycle_steps"]),
        steps=stats(r["steps"] for r in rows),
    )


def grade(data, root):
    name, study, official, raw, history, tips = data
    p = study["protocol"]
    pulse = p["adapter"] == "AgentPulse"
    assert (p["adapter"], p["schema"]) in (
        ("AgentTap", "rua-tap-1"),
        ("AgentPulse", "rua-pulse-1"),
    )
    assert (
        p["repos"] == PINS
        and p["assets"] == REV
        and p["sources"] == files() | (pulse_sources() if pulse else sources())
    )
    assert (
        p["endpoint"] == checkpoint.spec(p["profile"])
        and p["control"] == "joint"
        and p["env"] == "arx_x5"
    )
    assert p["engine"] == "compat-6.0.1" and p["software"]["simulator"][
        "external_build"
    ].startswith("6.0.1-")
    check_placement(p)
    native = check_result(official)
    restarts = []
    if history is not None:
        assert not history["runtime"]
        restarts = check_resume(history, p, official, raw)
    n = len(p["layouts"])
    assert len(tips) == len(raw) == n == len(set(p["layouts"]))
    assert [r["layout_id"] for r in native] == list(range(n))
    assert (
        p["development_ids"] == list(range(len(p["development_ids"])))
        and len(p["development_ids"]) <= n
    )
    rows = []
    for i, (r, v) in enumerate(zip(raw, native, strict=True)):
        assert "error" not in v
        q = check_trace(r, pulse=pulse)
        if root is not None:
            replay(
                root / name / f"{i:03d}", p["profile"], r, tap=not pulse, pulse=pulse
            )
        q.update(
            layout=i,
            native=v["success"],
            score=v["score"],
            dev=i in p["development_ids"],
        )
        rows.append(q)
    return dict(
        continuations=restarts,
        all=totals(rows),
        prior=totals([r for r in rows if r["dev"]]),
        new=totals([r for r in rows if not r["dev"]]),
        rows=rows,
    )


def separate(results, plans, pairs):
    assert not pairs
    return {}


if __name__ == "__main__":
    run_report(
        __doc__,
        ROOT / "docs/agent-rua/dojo/tap",
        "episodes.jsonl.xz",
        "study.json",
        capture,
        grade,
        separate,
        (
            "n",
            "native",
            "pressed",
            "loaded",
            "released",
            "claims",
            "false_finish",
            "status",
        ),
    )
