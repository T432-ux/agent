"""Rebuild the public regional choices, wrist baseline, grasp and outcome."""

import re
from rua_dojo.protocol import ROOT
from rua_intervention_report import run_report
from rua_survey.protocol import sources
from rua_delayed_audit import check_episode
from verify_rua_stream import ms
from verify_rua_carry import confirm
from verify_rua_panel import check_joint, grade_menu, sliding
import verify_rua_surface as parent

REPORT = ROOT / "docs/agent-rua/dojo/survey"


def check_trace(rows):
    first = rows[0]
    events = [e for r in rows for e in r["events"]]
    assert events[0]["event"] == "select" and events[0]["tick"] == 0
    tool = events[0]["response"]["text"]
    if tool != "H":
        return parent.check_trace(rows)

    def notes(label):
        return [e for e in events if e["event"] == label]

    def arrived(phase):
        return [e for e in notes("arrive") if e["phase"] == phase]

    for kind in (
        "select",
        "survey",
        "regions",
        "decision",
        "baseline",
        "stereo",
        "pinch",
        "lift",
        "held",
        "finish_hold",
    ):
        assert len(notes(kind)) <= 1
    assert len(notes("survey")) == 1 and notes("survey")[0]["tick"] == 0
    assert not any(
        notes(k)
        for k in (
            "measure",
            "keys",
            "propose",
            "bottom",
            "released",
            "review",
            "initial",
            "bind",
        )
    )
    regions = notes("regions")
    tick = regions[0]["tick"] if regions else None
    result = check_episode(rows, decision_tick=tick)
    assert result["instructions"] == [first["instruction"]]
    items = {}
    if regions:
        assert tick > 0 and rows[tick]["saved"]
        assert [a["side"] for a in arrived("park")] == ["left", "right"]
        assert arrived("park")[-1]["tick"] == tick
        items = regions[0]["surfaces"]
        assert 1 <= len(items) <= 16 and list(items) == [
            chr(65 + i) for i in range(len(items))
        ]
        for item in items.values():
            assert item["area"] > 75 and re.fullmatch("[0-9a-f]{64}", item["mask_sha"])
            u, v, w, h = item["box"]
            assert (
                u >= 0
                and v >= 0
                and u + w <= 640
                and v + h <= 480
                and min(w, h) >= 6
                and max(w, h) <= 174
            )
    calls = []
    for e in events:
        if "response" not in e:
            continue
        assert e["event"] in ("select", "decision")
        row, call = rows[e["tick"]], e["response"]
        assert (
            row["started"]
            <= call["sent"]
            <= call["first"]
            <= call["end"]
            <= row["decided"]
        )
        assert 0 < call["output_tokens"] <= 4 and call["input_tokens"] > 0
        assert all(
            re.fullmatch("[a-f0-9]{64}", call[k])
            for k in ("image_sha256", "request_sha256")
        )
        calls.append(call)
    assert calls and len(calls) == 1 + result["model_calls"]
    start, depth, grasp = notes("baseline"), notes("stereo"), notes("pinch")
    if not start:
        assert not depth and not grasp
        assert all(r["phase"] in ("initial", "park", "return") for r in rows)
    else:
        view = start[0]
        assert (
            view["tick"] == tick
            and result["proposal"] == view["tag"]
            and view["tag"] in items
        )
        side = view["side"]
        assert side in ("left", "right") and view["clearance"] >= 0.145
        assert len(view["joints"]) == len(view["pixels"]) == 2
        assert all(136 <= u <= 504 and 78 <= v <= 245 for u, v in view["pixels"])
        assert view["estimated"][:2] == items[view["tag"]]["table_hint"]
    if depth:
        assert start
        a, b = arrived("scan_left"), arrived("scan_right")
        assert len(a) == len(b) == 1 and a[0]["side"] == b[0]["side"] == side
        i, j = a[0]["tick"], b[0]["tick"]
        assert (
            tick < i < j == depth[0]["tick"] and rows[i]["saved"] and rows[j]["saved"]
        )
        key = "cam_" + side + "_wrist"
        assert rows[i]["images"][key] != rows[j]["images"][key]
        d = depth[0]
        assert 42 <= d["gap_mm"] <= 114 and d["measured"] >= 500 and d["elapsed_ms"] > 0
        assert all(0 <= x <= 1.25 for x in d["consistency_px"])
    else:
        assert not grasp
    if grasp:
        g = grasp[0]
        assert g["tick"] == j and g["side"] == side and g["elapsed_ms"] > 0
        assert g["candidates"] >= 1 and g["observations"]["points"] >= 125
        assert g["piece"]["xy"] == g["pick"]["xy"]
        assert (
            0.007 <= g["piece"]["width"] <= 0.075
            and 0.008 <= g["piece"]["height"] <= 0.128
        )
        assert 0 <= g["closed"] < g["opened"] <= 1
        assert g["high"] - g["pick"]["floor"] - g["pick"]["offset"] >= 0.115 - 1e-8
    for r in rows:
        if r["phase"] in ("scan_left", "scan_right"):
            assert start and r["tick"] >= tick
        if r["phase"] in ("approach", "lower", "close", "lift", "hold"):
            assert grasp and r["tick"] >= j
        if r["phase"] == "hold":
            assert (
                notes("lift")
                and notes("lift")[0]["seen"]
                and r["tick"] >= notes("lift")[0]["tick"]
            )
    for e in notes("lift"):
        assert grasp and e["elevated"] and confirm(e["proof"]) == e["seen"]
        assert (
            j
            < arrived("approach")[0]["tick"]
            < arrived("close")[0]["tick"]
            < arrived("lift")[0]["tick"]
            == e["tick"]
        )
    for e in notes("held"):
        assert notes("lift")[0]["seen"] and e["tick"] >= notes("lift")[0]["tick"] + 7
        confirm(e["proof"])
    if rows[-1]["terminal"] == "finished":
        assert events[-1]["event"] == "finish_hold" and len(notes("held")) == 1
        stable = notes("held")[0]["proof"]
        assert stable["held"] and stable["height"] >= 0.1
    else:
        assert not notes("finish_hold")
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
        baseline=bool(start),
        stereo=bool(depth),
        motion=bool(grasp),
        lifts=result["lifts"],
        stereo_ms=depth[0]["elapsed_ms"] if depth else None,
        plan_ms=grasp[0]["elapsed_ms"] if grasp else None,
        grip=grasp[0]["piece"] if grasp else None,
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
        data, root, "AgentSurvey", "rua-survey-1", sources, check_trace, "survey"
    )
    details = [r["detail"] for r in result["rows"] if r["selection"] == "H"]
    for key in ("baseline", "stereo", "motion", "lifts"):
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
            "baseline",
            "stereo",
            "motion",
            "false_finish",
            "status",
        ),
    )
