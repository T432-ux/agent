"""Audit active observation, assignments, release measurements and final native scores."""

from collections import Counter
from math import dist
import re

from rua_dojo.protocol import ROOT
from rua_intervention_report import run_report
from rua_surface.protocol import sources
from rua_delayed_audit import check_episode
from verify_rua_stream import ms
from verify_rua_carry import confirm
from verify_rua_panel import check_joint, grade_menu
import verify_rua_panel as parent

REPORT = ROOT / "docs/agent-rua/dojo/surface"


def check_trace(rows, *, fusion=False):
    first = rows[0]
    events = [e for r in rows for e in r["events"]]
    assert events[0]["event"] == "select" and events[0]["tick"] == 0
    tool = events[0]["response"]["text"]
    if tool not in ("H", "S"):
        return parent.check_trace(rows)

    def notes(label):
        return [e for e in events if e["event"] == label]

    assert len(notes("select")) == 1 and len(notes("initial")) <= 1
    assert len(notes("survey")) == 1 and notes("survey")[0]["tick"] == 0
    assert not any(
        notes(k) for k in ("measure", "keys", "propose", "bottom", "released")
    )
    chosen = notes("combined") if fusion and notes("combined") else notes("initial")
    tick = chosen[0]["tick"] if chosen else None
    result = check_episode(rows, decision_tick=tick)
    assert result["instructions"] == [first["instruction"]]
    if chosen:
        assert tick > 0 and rows[tick]["saved"]
        assert [x["side"] for x in notes("arrive") if x["phase"] == "park"] == [
            "left",
            "right",
        ]
        items = chosen[0]["surfaces"]
        assert list(items) == [chr(65 + i) for i in range(len(items))]
        assert all(
            p["height"] == p["width"]
            and 0.021 <= p["width"] <= 0.079
            and 0 <= p["residual"] <= 0.390001
            for p in items.values()
        )
    else:
        items = {}
    latest = first["started"]
    calls = []
    for e in events:
        if "response" not in e:
            continue
        assert e["event"] in ("select", "decision", "review")
        row = rows[e["tick"]]
        call = e["response"]
        assert (
            latest <= row["done"]
            and max(row["started"], latest)
            <= call["sent"]
            <= call["first"]
            <= call["end"]
            <= row["decided"]
        )
        assert (
            0 < call["output_tokens"] <= (4 if e["event"] == "select" else 14)
            and call["input_tokens"] > 0
        )
        assert all(
            re.fullmatch("[a-f0-9]{64}", call[k])
            for k in ("image_sha256", "request_sha256")
        )
        calls.append(call)
        latest = call["end"]
    assert calls and len(calls) == 1 + result["model_calls"]
    program = notes("program")
    if program:
        (p,) = program
        assert chosen and p["tick"] == tick and len(calls) >= 2
        order = p["order"]
        text = calls[-1]["text"]
        assert p["operation"] == text[0] and set(order) == set(text[1:]) <= items.keys()
        assert len(order) == len(set(order)) == len(text) - 1
        assert (tool == "H" and text[0] == "H" and len(order) == 1) or (
            tool == "S" and text[0] in ("T", "U") and 2 <= len(order) <= 4
        )
        if text[0] != "U":
            assert list(text[1:]) == order
    else:
        assert (
            not notes("bind") and not notes("finish_stack") and not notes("finish_hold")
        )
        assert all(r["phase"] in ("initial", "park", "return") for r in rows)
    state = None
    released = 0
    for e in events:
        kind = e["event"]
        if kind == "bind":
            assert program and state is None and e["tick"] >= tick
            state = "bound"
        elif kind == "lift":
            assert state == "bound" and e["elevated"]
            assert confirm(e["proof"]) == e["seen"]
            state = "confirmed" if e["seen"] else "lost"
        elif kind == "arrive" and e["phase"] == "release":
            assert state == "confirmed"
            state = "released"
            released += 1
        elif kind == "placement":
            assert state == "released" and e["error"] >= 0
            state = None
        elif kind == "held":
            assert tool == "H" and state == "confirmed"
            confirm(e["proof"])
    if rows[-1]["terminal"] == "finished":
        assert program and calls
        if tool == "S":
            assert state is None and events[-1]["event"] == "finish_stack"
            assert len(notes("assembled")) == 1 and len(notes("placement")) == len(
                order
            ) - 1 + len(notes("handoff"))
            assert [x["side"] for x in notes("arrive") if x["phase"] == "return"] == [
                "left",
                "right",
            ]
            for side, m in notes("survey")[0]["mounts"].items():
                assert (
                    dist(m["home"], rows[-1]["state"][side + "_arm_joint_state"])
                    < 0.086
                )
        else:
            assert len(notes("held")) == 1 and events[-1]["event"] == "finish_hold"
            assert (
                notes("held")[0]["proof"]["held"]
                and notes("held")[0]["proof"]["height"] >= 0.1
            )
    moved = next(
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
    detail = dict(
        count=len(items),
        view_tick=tick,
        proposal=result["proposal"],
        revision=result["revision"],
        program=bool(program),
        motion=len(notes("bind")),
        lifts=result["lifts"],
        released=released,
        measured=len(notes("placement")),
        handoff=len(notes("handoff")),
        seek=len(notes("seek")),
    )
    return dict(
        instruction=first["instruction"],
        selection=tool,
        input_sha=calls[0]["image_sha256"],
        steps=result["steps"],
        claim=result["terminal"] == "finished",
        status=result["terminal"],
        reason=result["reason"],
        calls=len(calls),
        input_tokens=sum(r["input_tokens"] for r in calls),
        output_tokens=sum(r["output_tokens"] for r in calls),
        first_reply_ms=ms(calls[0]["end"] - calls[0]["sent"]),
        decision_ms=ms((rows[tick] if tick else first)["decided"] - first["started"]),
        first_changed_command_ms=ms(moved["done"] - first["started"])
        if moved
        else None,
        elapsed_ms=result["elapsed_ms"],
        detail=detail,
    )


def grade(data, root):
    result = grade_menu(
        data, root, "AgentSurface", "rua-surface-1", sources, check_trace, "surface"
    )
    details = [r["detail"] for r in result["rows"] if r["selection"] in ("S", "H")]
    result["all"]["targets"] = dict(Counter(str(r["count"]) for r in details))
    for name in (
        "program",
        "motion",
        "lifts",
        "released",
        "measured",
        "handoff",
        "seek",
    ):
        result["all"][name] = sum(r[name] for r in details)
    return result


if __name__ == "__main__":
    run_report(
        __doc__,
        REPORT,
        "episodes.jsonl.xz",
        "study.json",
        parent.sliding.capture,
        grade,
        check_joint,
        (
            "n",
            "native",
            "selection",
            "targets",
            "program",
            "motion",
            "false_finish",
            "status",
        ),
    )
