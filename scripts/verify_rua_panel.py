"""Audit one vision-language entry point across multiple dual-arm operations."""

from collections import Counter
import re
from rua_dojo.protocol import PINS, REV, ROOT, files
from rua_intervention_report import run_report
from rua_revision import checkpoint
from rua_panel.protocol import sources
import verify_rua_glide as sliding
import verify_rua_tap as pressing
import verify_rua_dojo as grasping
from verify_rua_stream import ms, stats

REPORT = ROOT / "docs/agent-rua/dojo/panel"


def check_trace(rows):
    assert rows and rows[0]["saved"]
    initial = rows[0]
    events = [e for r in rows for e in r["events"]]
    assert (
        events[0]["event"] == "select"
        and sum(e["event"] == "select" for e in events) == 1
    )
    assert events[0]["tick"] == 0
    reply = events[0]["response"]
    tool = reply["text"]
    assert tool in ("H", "S", "K", "P", "X") and 0 < reply["output_tokens"] <= 4
    assert reply["input_tokens"] > 0
    assert all(
        re.fullmatch("[0-9a-f]{64}", reply[k])
        for k in ["image_sha256", "request_sha256"]
    )
    assert all(r["instruction"] == initial["instruction"] for r in rows)
    calls = []
    for e in events:
        if e["event"] in ("select", "keys", "decision", "review"):
            assert e["tick"] == 0
            calls.append(e["response"])
            if e["event"] == "keys" and "review" in e["response"]:
                calls.append(e["response"]["review"])
    previous = initial["started"]
    for request in calls:
        assert (
            previous
            <= request["sent"]
            <= request["first"]
            <= request["end"]
            <= initial["decided"]
        )
        previous = request["end"]
    details = {}
    if tool == "K":
        assert events[1]["event"] == "keys"
        sub = [dict(initial, events=initial["events"][1:]), *rows[1:]]
        q = pressing.check_trace(sub, pulse=True)
        assert q["proposed"] != "M" and q["program"] != "M"
        details = {
            k: q[k]
            for k in (
                "proposed",
                "program",
                "scope",
                "ordered",
                "seen_releases",
                "loaded",
                "released",
            )
        }
    elif tool == "P":
        assert len(calls) == 1
        q = sliding.check_trace(rows, steer=True)
        details = dict(
            contacts=len(q["plans"]), measured=len(q["views"]), slides=q["slides"]
        )
    else:
        assert not any(
            e["event"] in ("keys", "propose", "measure", "schedule") for e in events
        )
        q = grasping.check_episode(rows)
        if tool == "X":
            assert (
                len(rows) == 1
                and len(calls) == 1
                and q["steps"] == 0
                and q["terminal"] == "stopped"
            )
            assert [e["event"] for e in events] == ["select", "reason"]
            assert q["reason"] == "No complete tool selected"
        else:
            assert events[1]["event"] == "initial"
            plans = [e for e in events if e["event"] == "program"]
            assert len(plans) <= 1 and (not q["steps"] or plans)
            if plans:
                operation = plans[0]["operation"]
                assert operation in ({"H"} if tool == "H" else {"T", "U"})
                assert plans[0]["tick"] == 0
                assert (len(plans[0]["order"]) == 1) == (tool == "H")
            details = {
                k: q[k] for k in ("proposal", "revision", "colour_order", "lifts")
            }
            details["seek"] = q["events"].get("seek", 0)
            details["handoff"] = q["events"].get("handoff", 0)
    steps = sum(r["action"] is not None for r in rows)
    moving = next(
        (
            r
            for r in rows
            if r["action"] is not None
            and any(
                abs(v - w) > 1e-6
                for k, items in r["action"].items()
                for v, w in zip(items, r["state"][k], strict=True)
            )
        ),
        None,
    )
    return dict(
        instruction=initial["instruction"],
        selection=tool,
        input_sha=reply["image_sha256"],
        steps=steps,
        claim=rows[-1]["terminal"] == "finished",
        status=rows[-1]["terminal"] or "environment_end",
        reason=q["reason"],
        calls=len(calls),
        input_tokens=sum(x["input_tokens"] for x in calls),
        output_tokens=sum(x["output_tokens"] for x in calls),
        first_reply_ms=ms(reply["end"] - reply["sent"]),
        decision_ms=ms(initial["decided"] - initial["started"]),
        first_changed_command_ms=ms(moving["done"] - initial["started"])
        if moving
        else None,
        elapsed_ms=ms(rows[-1]["done"] - initial["started"]),
        detail=details,
    )


def totals(rows):
    return dict(
        n=len(rows),
        native=sum(r["native"] for r in rows),
        selection=dict(Counter(r["selection"] for r in rows)),
        status=dict(Counter(r["status"] for r in rows)),
        commands=sum(r["steps"] > 0 for r in rows),
        false_finish=sum(r["claim"] and not r["native"] for r in rows),
        claimed=sum(r["claim"] for r in rows),
        calls=sum(r["calls"] for r in rows),
        tokens={k: sum(r[k] for r in rows) for k in ("input_tokens", "output_tokens")},
        **{
            key: stats(r[key] for r in rows)
            for key in (
                "first_reply_ms",
                "decision_ms",
                "first_changed_command_ms",
                "elapsed_ms",
            )
        },
    )


def grade(data, root):
    return grade_menu(
        data, root, "AgentPanel", "rua-panel-1", sources, check_trace, "panel"
    )


def grade_menu(data, root, adapter, schema, hashes, trace, mode, *, excluded_tail=()):
    name, study, official, raw, history, tips = data
    p = study["protocol"]
    assert p["adapter"] == adapter and p["schema"] == schema
    assert (
        p["repos"] == PINS
        and p["assets"] == REV
        and p["sources"] == files("AgentFeedback") | hashes()
    )
    assert (
        p["endpoint"] == checkpoint.spec(p["profile"])
        and p["control"] == "joint"
        and p["env"] == "arx_x5"
    )
    assert p["engine"] == "compat-6.0.1" and p["software"]["simulator"][
        "external_build"
    ].startswith("6.0.1-")
    grasping.check_placement(p)
    native = grasping.check_result(official)
    restarts = []
    if history is not None:
        assert not history["runtime"]
        restarts = grasping.check_resume(history, p, official, raw)
    total = len(p["layouts"])
    n = len(raw)
    assert total == len(set(p["layouts"])) and n == len(tips)
    assert n + len(excluded_tail) == total
    assert tuple(excluded_tail) == tuple(range(n, total))
    assert [r["layout_id"] for r in native] == list(range(n))
    assert (
        p["development_ids"] == list(range(len(p["development_ids"])))
        and len(p["development_ids"]) <= total
    )
    rows = []
    for i, (r, v) in enumerate(zip(raw, native, strict=True)):
        assert "error" not in v
        row = trace(r)
        if root is not None:
            folder = root / name / f"{i:03d}"
            assert sliding.wrist.observations(r, folder) == tips[i]
            sliding.replay(folder, p["profile"], r, **{mode: True})
        row.update(
            layout=i,
            native=v["success"],
            score=v["score"],
            dev=i in p["development_ids"],
        )
        rows.append(row)
    return dict(
        task=p["task"],
        seed=p["seed"],
        continuations=restarts,
        all=totals(rows),
        rows=rows,
        prior=totals([r for r in rows if r["dev"]]),
        new=totals([r for r in rows if not r["dev"]]),
    )


def check_joint(results, plans, pairs):
    assert not pairs
    settings = {
        "task",
        "task_hash",
        "dependencies",
        "layouts",
        "development_ids",
        "seed",
    }
    common = None
    seen = set()
    for name, p in plans.items():
        controls = {k: v for k, v in p.items() if k not in settings}
        if common is None:
            common = controls
        assert controls == common
        key = (p["task"], p["seed"])
        assert key not in seen
        seen.add(key)
        assert results[name]["task"] == key[0] and results[name]["seed"] == key[1]
    return dict(tasks=len({x[0] for x in seen}), batches=len(seen))


if __name__ == "__main__":
    run_report(
        __doc__,
        REPORT,
        "episodes.jsonl.xz",
        "study.json",
        sliding.capture,
        grade,
        check_joint,
        ("n", "native", "selection", "commands", "false_finish", "status"),
    )
