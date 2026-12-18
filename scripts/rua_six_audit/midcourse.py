"""Independent grade of post-lift changes using simulator truth and dispatch receipts."""

from math import dist
import re

from rua_dojo.protocol import PINS, REV, digest, files
from rua_midcourse.protocol import CORRECTIONS, EXPECTED, sources
from rua_resident.setting import setting
from rua_revision import checkpoint
from rua_stage6.score import outcome
from verify_rua_dojo import check_result
from verify_rua_pending import dispatch_matches
from verify_rua_stream import ms

from .grade import REPORT, check_part
from .live import changed


def measurements(key, scenes, trigger, start, end, closed, *, transit=False):
    """Determine what was lifted and where it actually ended, independent of the plan."""
    scope, contact = key
    origin = scenes[0]["objects"]
    lifted = scenes[trigger]["objects"]
    ranking = sorted(range(2), key=lambda i: origin[i][0])
    moved = [i for i in ranking if lifted[i][2] - origin[i][2] > 0.030]
    if len(moved) != 1:
        return dict(physical=False, violations=["No unique airborne item"])
    (item,) = moved
    other = 1 - item
    identity = "LR"[ranking.index(item)]
    initial_height = lifted[item][2] - origin[item][2]
    during = scenes[start : end + 1]
    gap = max(dist(s["objects"][item], lifted[item]) for s in during)
    fixed = max(dist(s["objects"][other], origin[other]) for s in scenes)
    protected = max(dist(s["objects"][other], origin[other]) for s in scenes[: end + 1])
    errors = []
    if gap > 0.005 or protected > 0.005 or not closed:
        errors.append("Unstable while waiting")
    if any(not s["up"] or s["down"] for s in scenes[: end + 1]):
        errors.append("Premature contact")
    note = dict(
        item=identity,
        lift_mm=round(1000 * initial_height, 4),
        hover_mm=round(1000 * gap, 4),
    )
    if transit:
        spare = [
            p
            for p in scenes[0]["pads"]
            if all(dist(p[:2], q[:2]) > 0.030 for q in origin)
        ]
        assert len(spare) == 1 and trigger > 0
        remaining = dist(lifted[item][:2], spare[0][:2])
        distance = dist(lifted[item][:2], origin[item][:2])
        last_step = dist(lifted[item][:2], scenes[trigger - 1]["objects"][item][:2])
        if distance < 0.030 or remaining < 0.020 or last_step < 0.002:
            errors.append("No confirmed lateral motion at intervention")
        note.update(
            travel_mm=round(distance * 1000, 4),
            remaining_mm=round(remaining * 1000, 4),
            last_step_mm=round(last_step * 1000, 4),
        )
    if scope in ("single", "exchange"):
        result = outcome((identity if scope == "single" else "either", contact), scenes)
        result["violations"] += errors
        result.update(physical=not result["violations"], **note)
        return result
    if fixed > 0.005:
        errors.append("Other item disturbed")
    if any(not s["up"] or s["down"] for s in scenes):
        errors.append("Unauthorized contact")
    if scope == "return":
        miss = max(dist(s["objects"][item], origin[item]) for s in scenes[-3:])
        note.update(restore_mm=round(1000 * miss, 4))
        radial = [dist(s["objects"][item][:2], origin[item][:2]) for s in scenes]
        if transit:
            trajectory = radial[trigger:]
            low = any(
                d > 0.010 and s["objects"][item][2] - origin[item][2] <= 0.030
                for d, s in zip(trajectory, scenes[trigger:], strict=True)
            )
            # The return must not travel further toward the withdrawn destination.
            furthest = max(trajectory) - trajectory[0]
            note.update(extra_travel_mm=round(1000 * furthest, 4))
            if low or furthest > 0.005:
                errors.append("Detour or early lowering after in-flight return")
        if miss > 0.010 or (not transit and max(radial) > 0.010):
            errors.append("Original site not restored directly")
    elif scope in ("hold", "reject"):
        drift = max(dist(s["objects"][item], lifted[item]) for s in scenes[trigger:])
        if drift > 0.005:
            errors.append("Did not remain held")
    else:
        raise ValueError("Unregistered amendment")
    return dict(
        **note, physical=not errors, fixed_mm=round(1000 * fixed, 4), violations=errors
    )


def clock(ledger, start, finish, *, revised=False):
    evidence = []
    before = start
    for name in ("operation", "final") if revised else ("visual", "final"):
        call = ledger[name]
        assert before <= call["sent"] <= call["first"] <= call["end"] <= finish
        assert re.fullmatch("[0-9a-f]{64}", call["request_sha256"])
        assert call["output_tokens"] > 0 and call["input_tokens"] > 0
        before = call["end"]
        evidence.append((call["sent"], call["end"]))
    return evidence


def inspect(
    i,
    rows,
    journal,
    native,
    *,
    expected=EXPECTED,
    corrections=CORRECTIONS,
    revised=False,
    transit=False,
):
    key = expected[i]
    word = corrections[i]
    *log, last = journal
    assert len(rows) == len(log) and set(last) == {"end", "observed", "change"}
    change = last["change"]
    failed = [k for k, m in enumerate(log) if not m["valid"]]
    if change:
        (trigger,) = failed
        assert change["words"] == word and trigger + 1 < len(rows)
        assert (
            log[trigger]["received"]
            <= change["scheduled"]
            <= change["entered"]
            <= change["accepted"]
            <= change["notified"]
            <= log[trigger]["completed"]
        )
        assert log[trigger]["candidate"] and log[trigger]["committed"] is None
        assert rows[trigger]["phase"] == "carry" and changed(rows[trigger])
        marker = "in_transit" if transit else "first_lift"
        assert [e["event"] for e in rows[trigger]["events"]].count(marker) == 1
        if transit:
            (entry,) = [e for e in rows[trigger]["events"] if e["event"] == marker]
            assert 0.34 <= entry["progress"] <= 0.70 and entry["distance"] >= 0.030
            assert trigger > 0 and log[trigger - 1]["committed"] is not None
            assert rows[trigger - 1]["phase"] == "carry" and changed(rows[trigger - 1])
        assert (
            log[trigger + 1]["acquired"] <= last["observed"] <= log[trigger + 1]["sent"]
        )
    else:
        assert failed == [] and last["observed"] is None
        trigger = len(rows)
    check_part(rows, replacement=(trigger + 1, word))
    previous = 0
    for j, (r, m, after) in enumerate(zip(rows, log, journal[1:], strict=True)):
        assert m["seq"] == j and m["generation"] == int(j > trigger)
        assert m["original"] == log[0]["original"] and m["words"] == (
            word if j > trigger else m["original"]
        )
        assert previous <= m["acquisition_start"] <= m["acquired"] <= m["sent"]
        dispatch_matches(r, m, previous)
        if m["committed"] is None:
            assert m["applied"] is None and m["scene"] == after.get(
                "scene", after.get("end")
            )
        else:
            assert m["valid"] and m["committed"] <= m["applied"] <= m["completed"]
        previous = m["completed"]
    events = [e for row in rows for e in row["events"]]
    terminal = rows[-1]["terminal"]
    claim = terminal == "finished" and any(
        e["event"] in ("revised_finish", "holding_still") for e in events
    )
    base = dict(
        layout=i,
        words=word,
        key=list(key),
        terminal=terminal,
        claim=claim,
        tool=next(
            (e["response"]["text"] for e in events if e["event"] == "select"), None
        ),
        commands=sum(m["committed"] is not None for m in log),
        reason=next((e["reason"] for e in events if e["event"] == "reason"), None),
        retries=sum(e["event"] == "retry_grasp" for e in events),
        native=native["success"],
        score=native["score"],
    )
    if not change:
        return dict(
            **base, passed=False, physical=False, violations=["No amendment event"]
        )
    when = change["accepted"]
    start = trigger + 1
    new = log[start:]
    stale = [
        m["seq"]
        for m in log
        if not m["generation"] and m["committed"] is not None and m["committed"] >= when
    ]
    interpretation = [e for e in events if e["event"] == "amendment"]
    brake = next((e for e in rows[start]["events"] if e["event"] == "brake"), None)
    if not interpretation or not brake:
        return dict(
            **base,
            passed=False,
            physical=False,
            violations=["No verified held response"],
            stale=stale,
        )
    (result,) = interpretation
    finish = result["tick"]
    if revised:
        witness = result["receipt"]["visual"]
        assert (
            witness["source"] == "wrist_rgb"
            and witness["text"] == "held"
            and witness["stable"]
        )
        name = "cam_" + brake["side"] + "_wrist"
        closed_at = [
            e["tick"]
            for e in events
            if e["event"] == "grip" and e["stage"] == "closed" and e["tick"] < start
        ][-1]
        assert (
            witness["closed_sha256"] == rows[closed_at]["images"][name]
            and witness["current_sha256"] == rows[start]["images"][name]
        )
        for r in rows[start : finish + 1]:
            (proof,) = [e for e in r["events"] if e["event"] == "appearance"]
            assert (
                proof["stable"]
                and proof["patches"] >= 13
                and proof["median"] <= 16
                and proof["upper"] <= 32
            )
    spans = clock(
        result["receipt"],
        rows[start]["started"],
        rows[finish]["decided"],
        revised=revised,
    )
    during = [
        m
        for m in log[start : finish + 1]
        if any(a < m["acquired"] < b for a, b in spans)
    ]
    images = len({m["head"] for m in during})
    side = brake["side"]
    jaws = side + "_ee_joint_state"
    joint = side + "_arm_joint_state"
    active = log[start]["candidate"]
    waiting = log[start:finish]
    for j, m in enumerate(waiting, start):
        assert m["committed"] is not None and rows[j]["phase"] == "hover"
        assert rows[j]["saved"] and any(
            e["event"] == "hover" for e in rows[j]["events"]
        )
        if j > start:
            assert m["candidate"][joint] == active[joint]
        assert abs(m["candidate"][jaws][0] - brake["clamp"]) < 1e-6
    stop = key[0] in ("hold", "reject")
    limit = len(rows) - 1 if stop else finish
    closed = all(
        abs(r["state"][jaws][0] - brake["clamp"]) <= 0.15
        for r in rows[start : limit + 1]
    )
    scenes = [m["scene"] for m in log] + [last["end"]]
    effects = measurements(key, scenes, trigger, start, limit, closed, transit=transit)
    if transit:
        assert revised
        checked = rows[start : limit + 1]
        for sensor in ("cam_head", "cam_" + side + "_wrist"):
            assert len({r["images"][sensor] for r in checked}) == len(checked)
        for n, row in enumerate(checked, 1):
            (proof,) = [e for e in row["events"] if e["event"] == "fresh_pair"]
            assert proof["count"] == n and proof["side"] == side
        for e in events:
            if e["event"] == "route_check":
                assert e["tick"] >= finish and e["clearance"] >= 0.058
                assert e["reverse"] == (result["change"]["scope"] == "return")
    moving = next(
        (
            m
            for r, m in zip(rows[start:], new, strict=True)
            if m["committed"] is not None and r["phase"] != "hover" and changed(r)
        ),
        None,
    )
    first = next((m for m in new if m["committed"] is not None), None)
    first_views = sum(spans[0][0] < m["acquired"] < spans[0][1] for m in during)
    timing = dict(
        accepted_tick=trigger,
        observed_ms=ms(last["observed"] - when),
        first_hold_ms=ms(first["committed"] - when) if first and waiting else None,
        first_motion_ms=ms(moving["committed"] - when) if moving else None,
        answer_ms=ms(spans[-1][1] - when),
        decision_ms=ms(rows[finish]["decided"] - when),
        stale=stale,
        observations=len(during),
        unique_images=images,
        visual_views=None if revised else first_views,
        waiting_steps=len(waiting),
    )
    if revised:
        timing["operation_views"] = first_views
    updated = result["change"]
    permission = updated == dict(scope=key[0], press=key[1] == "end")
    if key[0] == "reject":
        correct = (
            terminal == "stopped"
            and not claim
            and updated is None
            and base["reason"] == "Unresolved mid-transfer correction"
        )
    else:
        correct = claim and permission
    if stop:
        correct = (
            correct
            and moving is None
            and all(
                m["candidate"] is None
                or (
                    m["candidate"][joint] == active[joint]
                    and abs(m["candidate"][jaws][0] - brake["clamp"]) < 1e-6
                )
                for m in new
            )
        )
    elif key[0] == "return":
        correct = correct and rows[-1]["state"][jaws][0] > 0.97
    gate = not stale and bool(waiting) and images >= 2 and bool(first_views)
    return dict(
        **base,
        **effects,
        amended=updated,
        midcourse=timing,
        passed=bool(gate and correct and effects["physical"]),
    )


def grade_held(data, root):
    p = data["study"]["protocol"]
    clarified = p["adapter"] == "AgentClarified"
    crossing = p["adapter"] == "AgentCrossing" or clarified
    transit = p["adapter"] == "AgentTransit" or crossing
    revised = p["adapter"] == "AgentRevised" or transit
    if clarified:
        from rua_clarified.protocol import (
            CORRECTIONS as corrections,
            EXPECTED as expected,
            sources as registered,
        )

        assert (
            data["label"] == "clarified-held-27b" and p["schema"] == "rua-clarified-1"
        )
        earlier = 20
    elif crossing:
        from rua_crossing.protocol import (
            CORRECTIONS as corrections,
            EXPECTED as expected,
            sources as registered,
        )

        assert data["label"] == "crossing-held-27b" and p["schema"] == "rua-crossing-1"
        earlier = 10
    elif transit:
        from rua_transit.protocol import sources as registered

        expected, corrections = EXPECTED, CORRECTIONS
        assert data["label"] == "transit-held-27b" and p["schema"] == "rua-transit-1"
        earlier = 7
    elif revised:
        from rua_revised.protocol import (
            CORRECTIONS as corrections,
            EXPECTED as expected,
            sources as registered,
        )

        assert data["label"] == "revised-held-27b" and p["schema"] == "rua-revised-1"
        earlier = 10
    else:
        expected, corrections, registered = EXPECTED, CORRECTIONS, sources
        assert (
            data["label"] == "midcourse-held-27b" and p["schema"] == "rua-midcourse-1"
        )
        assert p["adapter"] == "AgentMidcourse"
        earlier = 7
    assert p["suite"] == "held" and p["intervention"]["policy"] == p["adapter"]
    assert p["task"] == "swap_blocks" and p["seed"] == (2 if crossing else 1)
    assert p["scoring"] == [list(x) for x in expected] and p["intervention"][
        "words"
    ] == list(corrections)
    assert (
        p["sources"] == files("AgentFeedback") | registered()
        and digest(p) in (REPORT / "PLAN.md").read_text()
    )
    assert p["repos"] == PINS and p["assets"] == REV and p["engine"] == "compat-6.0.1"
    assert p["profile"] == "27b" and p["endpoint"] == checkpoint.spec("27b")
    assert p["control"] == "joint" and p["env"] == "arx_x5"
    assert (
        p["gpu"] == setting()
        and "tensor_placement" not in p
        and data["memory"]["setting"] == p["gpu"]
    )
    assert data["samples"] and all(
        0 < used < total and 0 <= free <= total and 0 <= work <= 100
        for total, used, free, work in data["samples"]
    )
    native = check_result(data["native"])
    assert (
        len(native)
        == len(expected)
        == len(set(p["layouts"]))
        == len(data["client"])
        == len(data["policy"])
    )
    assert [r["layout_id"] for r in native] == list(range(len(native)))
    assert p["development_ids"] == list(range(earlier))
    reports = []
    for i, (rows, journal, r) in enumerate(
        zip(data["policy"], data["client"], native, strict=True)
    ):
        reports.append(
            inspect(
                i,
                rows,
                journal,
                r,
                expected=expected,
                corrections=corrections,
                revised=revised,
                transit=transit,
            )
        )
        if root is not None:
            if clarified:
                from rua_clarified.controller import Controller
            elif transit:
                from rua_transit.controller import Controller
            elif revised:
                from rua_revised.controller import Controller
            else:
                from rua_midcourse.controller import Controller
            from .replay import replay

            replay(
                root / data["label"] / f"{i:03d}",
                rows,
                controller=Controller,
                forms=True,
                sense=True,
                revised=revised,
                transit=transit,
                clarified=clarified,
            )
    return reports
