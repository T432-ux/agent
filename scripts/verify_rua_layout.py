"""Verify the proposed assignment, measured vacancies, transfer and pulse order."""

import math
import re

from rua_dojo.protocol import ROOT
from rua_intervention_report import run_report
from rua_layout.protocol import sources
from rua_layout.schedule import parse, route, valid
from rua_pulse.limits import bound, demand, sense, visible_release
from verify_rua_tap import height
from rua_delayed_audit import check_episode
from verify_rua_stream import ms
from verify_rua_carry import confirm
from verify_rua_panel import check_joint, grade_menu, sliding
import verify_rua_survey as parent

REPORT = ROOT / "docs/agent-rua/dojo/layout"


def bottom(rows, e, history):
    t, side, path = e["tick"], e["side"], e["path"]
    assert 2 <= len(path) <= 27 and t >= len(path)
    floor = bound(history)
    assert e["minimum"] == floor
    z = height(rows[t - len(path)], side)
    idle = 0
    for j, (command, obs) in enumerate(path, t - len(path)):
        assert idle < 2 and rows[j]["phase"] == "press" and rows[j]["action"]
        assert math.isclose(command, demand(z, floor, idle), abs_tol=1e-8)
        assert math.isclose(obs, height(rows[j + 1], side), abs_tol=1e-8)
        assert (
            0 <= rows[j + 1]["state"][side + "_ee_joint_state"][0] <= 1
            and obs - z <= 0.005
        )
        settled, contact = sense(z, command, obs, floor)
        idle = idle + 1 if settled else 0
        z = obs
    assert idle == 2 and e["contact"] is contact
    return z


def inventory(events, rows, *, uncover=False, compile_assignment=None):
    # Each accepted prefix must be a prefix of exactly the assigned program.
    # A stopped episode may end between any two of the required events.
    names = {
        "transfer",
        "bind",
        "lift",
        "placement",
        "occupancy",
        "acknowledge",
        "bottom",
        "released",
        "button_returned",
        "arranged",
        "finish_layout",
    }
    actions = [e for e in events if e["event"] in names]
    assignments = [e for e in events if e["event"] == "assignment"]
    readings = [e for e in events if e["event"] == "board"]
    decisions = [e for e in events if e["event"] == "decision"]
    approvals = [e for e in events if e["event"] == "approval"]
    assert max(map(len, (readings, decisions, approvals, assignments))) <= 1
    assert len(assignments) <= len(approvals) <= len(decisions) <= len(readings)
    info = dict(
        assigned=False, planned=0, moved=0, placed=0, pressed=0, released=0, seen=0
    )
    if not assignments:
        assert not actions and all(
            r["phase"] in ("initial", "park", "return") for r in rows
        )
        return info
    choice = assignments[0]
    view = readings[0]
    assert approvals[0]["response"]["text"] == "Y"
    assert all(v["tick"] == choice["tick"] for v in [view, decisions[0], approvals[0]])
    at = tuple(view["state"])
    pads = view["pads"]
    assert valid(at, len(pads)) and len(view["pieces"]) == len(at)
    text = decisions[0]["response"]["text"]
    if compile_assignment:
        goal = compile_assignment(view, text, approvals[0]["response"])
        path = goal.moves
        confirmations = goal.confirmations
        assert choice == dict(event="assignment", tick=view["tick"], **goal.receipt())
        info.update(
            frequency=goal.frequency,
            ordered=goal.ordered,
            confirmations=list(confirmations),
        )
    else:
        goal = parse(text, at, len(pads), view["switches"])
        path = route(at, goal.positions, [p["xy"] for p in pads])
        assert (
            choice["goals"] == list(goal.positions) and choice["signal"] == goal.signal
        )
        assert choice["moves"] == [vars(m) for m in path]
        confirmations = () if goal.signal == "-" else tuple(range(len(path)))
    info.update(
        assigned=True,
        planned=len(path),
        initial=list(at),
        goal=list(goal.positions),
        signal=goal.signal,
    )
    expected = []
    for i, m in enumerate(path):
        after = m.apply(at)
        expected.extend(
            (name, i, at, after)
            for name in ("transfer", "bind", "lift", "placement", "placed")
        )
        if i in confirmations:
            expected.extend(
                (name, i, at, after)
                for name in (
                    "acknowledge",
                    "bottom",
                    "released",
                    "button_returned",
                    "confirmed",
                )
            )
        at = after
    assert at == goal.positions
    expected.extend((name, None, at, at) for name in ("arranged", "finish_layout"))
    assert len(actions) <= len(expected)
    history = []
    good = True
    low = lift = start_cap = None
    for e, (name, i, before, after) in zip(actions, expected):
        assert good and e["tick"] >= choice["tick"]
        event = e["event"] if e["event"] != "occupancy" else e["stage"]
        assert event == name and e.get("turn", i) == i
        if name == "transfer":
            assert tuple(e["locations"]) == before
            assert all(e[k] == v for k, v in vars(path[i]).items())
            info["moved"] += 1
        elif name == "bind":
            m = path[i]
            assert (
                e["place"]
                and math.dist(e["source"]["xy"], pads[m.source]["xy"]) < 0.026
            )
            assert math.dist(e["place"]["xy"], pads[m.destination]["xy"]) < 1e-6
        elif name == "lift":
            good = confirm(e["proof"])
            assert e["seen"] == good and e["elevated"]
        elif name == "placement":
            assert e["error"] >= 0
        elif name in ("placed", "confirmed"):
            assert tuple(e["locations"]) == after and len(e["observed"]) == len(after)
            assert e["elapsed_ms"] > 0 and rows[e["tick"]]["saved"]
            for p, j, old in zip(e["observed"], after, view["pieces"], strict=True):
                assert math.dist(p["xy"], pads[j]["xy"]) <= 0.17 * pads[j]["diameter"]
                assert abs(p["width"] - old["width"]) <= 0.007
            info["placed" if name == "placed" else "seen"] += 1
        elif name in ("acknowledge", "bottom", "released", "button_returned"):
            assert e["key"] == goal.signal
            if name in ("acknowledge", "button_returned"):
                assert (
                    math.dist(e["cap"]["xy"], view["switches"][goal.signal]["xy"])
                    < 0.020
                )
                if name == "acknowledge":
                    side = e["side"]
                    start_cap = e["cap"]
                    low = lift = None
                elif uncover:
                    from rua_uncover.proof import same_control

                    assert low and lift and start_cap
                    assert same_control(start_cap, e["cap"], e["rim"])
                    assert e["source"] == (
                        "immediate" if lift["visible"] else "wrist_and_retreat"
                    )
                    assert lift["visible"] or (
                        lift["exposed"] and visible_release(low["rim"], e["rim"])
                    )
                    assert rows[e["tick"]]["saved"] and e["tick"] > lift["tick"]
            else:
                assert side == e["side"] and e["rep"] == i
                if name == "bottom":
                    low = e
                    z = bottom(rows, e, history)
                    info["pressed"] += 1
                else:
                    assert math.isclose(
                        e["height"], height(rows[e["tick"]], side), abs_tol=1e-8
                    )
                    assert abs(e["height"] - 0.064) < 0.002501
                    assert visible_release(low["rim"], e["rim"]) is e["visible"]
                    if uncover:
                        from rua_uncover.proof import exposed

                        lift = e
                        assert exposed(e["wrist"]) is e["exposed"]
                        assert rows[low["tick"] - len(low["path"])]["saved"]
                    good = (
                        low["contact"]
                        and (uncover or e["visible"])
                        and z < 0.056
                        and e["height"] - z >= 0.008
                    )
                    if good:
                        history.append(z)
                    info["released"] += 1
        elif name == "arranged":
            assert tuple(e["goals"]) == goal.positions
            if compile_assignment:
                assert tuple(e["confirmations"]) == confirmations
    authorized = False
    for row in rows:
        for e in row["events"]:
            if e["event"] == "acknowledge":
                assert not authorized
                authorized = True
            elif e["event"] == "button_returned":
                assert authorized
                authorized = False
        if (
            row["phase"]
            in ("above_button", "over_button", "press", "lift_button", "clear_button")
            and row["action"]
        ):
            assert authorized
    if rows[-1]["terminal"] == "finished":
        assert good and not authorized and len(actions) == len(expected)
        assert events[-1]["event"] == "finish_layout"
        assert info["seen"] == len(confirmations)
        assert [
            e["side"]
            for e in events
            if e["event"] == "arrive" and e["phase"] == "return"
        ] == ["left", "right"]
        for side, mount in next(
            e["mounts"] for e in events if e["event"] == "survey"
        ).items():
            assert (
                max(
                    abs(x - y)
                    for x, y in zip(
                        mount["home"],
                        rows[-1]["state"][side + "_arm_joint_state"],
                        strict=True,
                    )
                )
                <= 0.035
            )
    else:
        assert len(actions) < len(expected)
    return info


def check_trace(rows, *, readback=False, uncover=False, compile_assignment=None):
    events = [e for r in rows for e in r["events"]]
    assert events[0]["event"] == "select" and events[0]["tick"] == 0
    if events[0]["response"]["text"] != "G":
        return parent.check_trace(rows)
    first = rows[0]
    tick = next((e["tick"] for e in events if e["event"] == "board"), None)
    decision_limit = 80 if compile_assignment else 12
    result = check_episode(
        rows,
        decision_tick=tick,
        finishes=("finish_layout",),
        decision_limit=decision_limit,
    )
    assert result["instructions"] == [first["instruction"]]
    assert len([e for e in events if e["event"] == "survey" and e["tick"] == 0]) == 1
    if tick is not None:
        assert tick > 0 and rows[tick]["saved"]
        assert [
            e["side"] for e in events if e["event"] == "arrive" and e["phase"] == "park"
        ] == ["left", "right"]
    calls = []
    latest = first["started"]
    for e in events:
        if "response" not in e:
            continue
        assert e["event"] == ("select", "decision", "approval")[len(calls)]
        row, q = rows[e["tick"]], e["response"]
        assert (
            max(row["started"], latest)
            <= q["sent"]
            <= q["first"]
            <= q["end"]
            <= row["decided"]
        )
        assert (
            q["input_tokens"] > 0
            and 0
            < q["output_tokens"]
            <= (4, decision_limit, 80 if readback else 3)[len(calls)]
        )
        assert re.fullmatch("[a-f0-9]{64}", q["request_sha256"])
        if e["event"] != "approval":
            assert re.fullmatch("[a-f0-9]{64}", q["image_sha256"])
        else:
            assert q["text"] in ("Y", "N")
        latest = q["end"]
        calls.append(q)
    info = inventory(
        events, rows, uncover=uncover, compile_assignment=compile_assignment
    )
    info.update(
        program=result["proposal"],
        approved=len(calls) == 3 and calls[-1]["text"] == "Y",
    )
    changed = next(
        (
            r
            for r in rows
            if r["action"] is not None
            and any(
                abs(x - y) > 1e-6
                for k, v in r["action"].items()
                for x, y in zip(v, r["state"][k], strict=True)
            )
        ),
        None,
    )
    return dict(
        instruction=first["instruction"],
        selection="G",
        input_sha=calls[0]["image_sha256"],
        steps=result["steps"],
        claim=result["terminal"] == "finished",
        status=result["terminal"],
        reason=result["reason"],
        calls=len(calls),
        input_tokens=sum(q["input_tokens"] for q in calls),
        output_tokens=sum(q["output_tokens"] for q in calls),
        first_reply_ms=ms(calls[0]["end"] - calls[0]["sent"]),
        decision_ms=ms((rows[tick] if tick else first)["decided"] - first["started"]),
        first_changed_command_ms=ms(changed["done"] - first["started"])
        if changed
        else None,
        elapsed_ms=result["elapsed_ms"],
        detail=info,
    )


def grade(data, root):
    result = grade_menu(
        data, root, "AgentLayout", "rua-layout-1", sources, check_trace, "layout"
    )
    details = [r["detail"] for r in result["rows"] if r["selection"] == "G"]
    for key in (
        "assigned",
        "planned",
        "moved",
        "placed",
        "pressed",
        "released",
        "seen",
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
            "assigned",
            "placed",
            "pressed",
            "false_finish",
            "status",
        ),
    )
