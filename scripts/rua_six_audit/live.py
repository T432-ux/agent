"""Cross-check the independent clock, generation barrier, live frames and physical result."""

from itertools import chain
import re

from rua_dojo.protocol import PINS, REV, digest, files
from rua_live.protocol import sources
from rua_pending.AgentPending.gate import hands_open
from rua_pending.protocol import design
from rua_revision import checkpoint
from rua_stage6.score import INTERRUPT, outcome
from verify_rua_dojo import check_placement, check_result
from verify_rua_pending import dispatch_matches
from verify_rua_stream import ms
from .grade import REPORT, check_part, split


def changed(row):
    return row["action"] is not None and any(
        abs(x - y) > 1e-5
        for k, values in row["action"].items()
        for x, y in zip(values, row["state"][k], strict=True)
    )


def audit_jobs(rows, log, jobs):
    begins = [
        (r["tick"], e["role"])
        for r in rows
        for e in r["events"]
        if e["event"] == "submitted"
    ]
    assert begins == [(v["tick"], v["role"]) for v in jobs]
    assert len(set(begins)) == len(begins)
    evidence = []
    for j in jobs:
        t = j["tick"]
        role = j["role"]
        assert (
            role in ("select", "plan")
            and rows[t]["started"] <= j["started"] <= j["ended"]
        )
        returned = [
            (r, e)
            for r in rows
            for e in r["events"]
            if e["event"] == "received" and e["origin"] == t and e["role"] == role
        ]
        if returned:
            ((last, event),) = returned
            assert event["role"] == role and last["decided"] >= j["ended"]
            assert not j["revoked"]
            for e in last["events"]:
                if e["event"] == "select" and role == "select":
                    assert e["response"] == j["response"]
                elif e["event"] == "readings" and role == "plan":
                    assert e["responses"] == j["responses"]
        end = returned[0][0]["tick"] if returned else rows[-1]["tick"]
        for step in rows[t : end + 1]:
            (watch,) = [
                e
                for e in step["events"]
                if e["event"] == "watch" and e["origin"] == t and e["role"] == role
            ]
            assert watch["role"] == role and step["saved"]
            if step["tick"] < end or not returned:
                assert not changed(step)
            if not watch["stable"]:
                assert step["action"] is None and step["terminal"] == "stopped"
        replies = [j["response"]] if role == "select" else list(j["responses"].values())
        last = j["started"]
        for reply in replies:
            assert last <= reply["sent"] <= reply["first"] <= reply["end"] <= j["ended"]
            assert reply["input_tokens"] > 0 and reply["output_tokens"] > 0
            assert re.fullmatch(r"[0-9a-f]{64}", reply["request_sha256"])
            last = reply["end"]
            during = [
                m
                for m in log[t : end + 1]
                if reply["sent"] < m["acquired"] < reply["end"]
            ]
            dt = (
                during[-1]["acquired"] - during[0]["acquired"]
                if len(during) > 1
                else None
            )
            evidence.append(
                dict(
                    role=role,
                    submitted=t,
                    received=returned[0][0]["tick"] if returned else None,
                    frames=len(during),
                    images=len({m["head"] for m in during}),
                    span_ns=dt,
                    sent=reply["sent"],
                    end=reply["end"],
                    revoked=j["revoked"],
                )
            )
    return evidence


def analyse_live(i, parts, log, jobs, native, *, frame_trigger=False):
    spec = design()
    case = spec["requests"][i]
    key = INTERRUPT[i]
    cancel = case["replacement"] is None
    end = log[-1]
    assert set(end) == {"end", "change", "observed", "role"}
    expected = "plan" if case["tick"] else "select"
    assert end["role"] == expected
    old = parts[0]
    rows = list(chain.from_iterable(parts))
    messages = log[:-1]
    assert len(rows) == len(messages) and len(parts) <= 2 and len(parts) == len(jobs)
    last = 0
    for t, (r, m, after) in enumerate(zip(rows, messages, log[1:], strict=True)):
        assert last <= m["acquired"] <= m["sent"] and m["seq"] == t
        assert m["generation"] == int(t >= len(old))
        assert m["words"] == (
            case["replacement"] if m["generation"] else old[0]["instruction"]
        )
        dispatch_matches(r, m, last)
        if m["committed"] is None:
            assert m["scene"] == after.get("scene", after.get("end"))
        else:
            assert m["valid"] and m["committed"] <= m["applied"] <= m["completed"]
        last = m["completed"]
    original = audit_jobs(old, messages[: len(old)], jobs[0])
    extra = (
        audit_jobs(parts[1], messages[len(old) :], jobs[1]) if len(parts) > 1 else []
    )
    change = end["change"]
    timing = dict(
        overlap=False,
        stale=[],
        response_ms=None,
        invalidation_ms=None,
        first_new_command_ms=None,
        first_new_motion_ms=None,
        first_new_transfer_ms=None,
        old_wait_ms=None,
        proof=original + extra,
    )
    guarded = False
    if change:
        assert change["words"] == case["replacement"]
        t = change["accepted"]
        delay_ns = int(spec["scheduled_delay_seconds"] * 1e9)
        if frame_trigger:
            (submitted,) = [job["tick"] for job in jobs[0] if job["role"] == expected]
            assert len(old) == submitted + 3
            target = messages[submitted + 2]
            assert (
                target["received"]
                <= change["scheduled"]
                <= change["notified"]
                <= target["completed"]
            )
            assert not target["valid"] and target["committed"] is None
            assert all(
                m["valid"]
                for m in messages[: submitted + 2] + messages[submitted + 3 :]
            )
            delay_ns = 0
        assert (
            change["scheduled"] + delay_ns
            <= change["entered"]
            <= t
            <= change["notified"]
        )
        if end["observed"]:
            assert t <= end["observed"]
        fresh = [
            (m["committed"], r)
            for m, r in zip(messages, rows, strict=True)
            if m["generation"] and m["committed"] is not None
        ]
        assert all(when >= t for when, _ in fresh)
        assert all(
            m["generation"] == 0 and m["completed"] >= t
            for m in messages
            if not m["valid"]
        )
        overlap = [
            q for q in original if q["sent"] < t < q["end"] and q["role"] == expected
        ]
        stale = [
            m["seq"]
            for m in messages
            if not m["generation"]
            and m["committed"] is not None
            and m["committed"] >= t
        ]
        guarded = all(
            hands_open(r["state"])
            and (not r["action"] or hands_open(r["action"]))
            and (r["phase"] in ("waiting_select", "waiting_plan", "park"))
            for r in old
        )

        def when(predicate):
            return next((ms(at - t) for at, r in fresh if predicate(r)), None)

        timing.update(
            overlap=len(overlap) == 1,
            stale=stale,
            guarded=guarded,
            old_wait_ms=ms(overlap[0]["end"] - t) if overlap else None,
            invalidation_ms=ms(t - change["entered"]),
            response_ms=ms(end["observed"] - t)
            if end["observed"] is not None
            else None,
            first_new_command_ms=when(lambda _: True),
            first_new_motion_ms=when(changed),
            first_new_transfer_ms=when(
                lambda r: any(e["event"] == "transfer" for e in r["events"])
            ),
        )
        timing["inflight_views"] = sum(z["frames"] for z in overlap)
        timing["unconsumed"] = bool(overlap and overlap[0]["received"] is None)
        if frame_trigger:
            timing["distinct_views"] = sum(z["images"] for z in overlap)
        if cancel:
            assert len(parts) == 1
    steps = [m["scene"] for m in messages if m["committed"] is not None]
    score = outcome(key, steps + [end["end"]])
    events = [e for r in parts[-1] for e in r["events"]]
    claim = (
        not cancel
        and len(parts) == 2
        and rows[-1]["terminal"] == "finished"
        and any(e["event"] == "finish_layout" for e in events)
    )
    ok = bool(
        guarded
        and timing["overlap"]
        and timing["inflight_views"] >= 2
        and (not frame_trigger or timing["distinct_views"] >= 2)
        and not timing["stale"]
        and timing["unconsumed"]
        and end["observed"] is not None
        and (claim or cancel)
    )
    return dict(
        layout=i,
        words=case["replacement"],
        key=list(key),
        timing=timing,
        native=native["success"],
        score=native["score"],
        claim=claim,
        commands=len(steps),
        terminal=rows[-1]["terminal"],
        reason=next((e["reason"] for e in events if e["event"] == "reason"), None),
        retries=sum(e["event"] == "retry_grasp" for e in events),
        resets=sum(e["event"] == "reset_grasp" for e in events),
        grips=[e for e in events if e["event"] == "grip"],
        **score,
        passed=bool(ok and score["physical"]),
    )


def grade_live(data, root=None):
    p = data["study"]["protocol"]
    assert digest(p) in (REPORT / "PLAN.md").read_text()
    rapid = p["adapter"] == "AgentRapid"
    if "gpu" in p:
        if rapid:
            from rua_rapid.protocol import sources as gpu_sources

            assert p["schema"] == "rua-rapid-1" and data["label"] == "rapid-frames-27b"
            assert p["intervention"]["trigger_frames"] == 2
            assert p["intervention"]["scheduled_delay_seconds"] is None
        else:
            from rua_live_gpu.protocol import sources as gpu_sources

            assert p["schema"] == "rua-live-gpu-1" and data["label"] == "live-gpu-27b"
        from rua_resident.setting import setting

        assert p["gpu"] == setting() and "tensor_placement" not in p
        assert p["sources"] == files("AgentFeedback") | gpu_sources()
        assert (
            data["memory"]["setting"] == p["gpu"]
            and data["memory"]["service_mib"] > 16000
        )
        assert data["samples"] and all(
            0 < used < total and 0 <= free <= total and 0 <= work <= 100
            for total, used, free, work in data["samples"]
        )
    else:
        assert not rapid
        assert p["sources"] == files("AgentFeedback") | sources()
        assert p["schema"] == "rua-live-1" and data["label"] == "live-interrupt-27b"
    assert p["adapter"] in ("AgentRapid", "AgentLive") and p["suite"] == "interrupt"
    assert p["intervention"]["policy"] == p["adapter"]
    assert p["task"] == "swap_blocks" and p["repos"] == PINS and p["assets"] == REV
    assert p["profile"] == "27b" and p["endpoint"] == checkpoint.spec("27b")
    assert (
        p["engine"] == "compat-6.0.1"
        and p["control"] == "joint"
        and p["env"] == "arx_x5"
    )
    assert p["scoring"] == [list(k) for k in INTERRUPT]
    assert p["intervention"]["requests"] == design()["requests"]
    check_placement(p)
    native = check_result(data["native"])
    n = len(INTERRUPT)
    assert (
        len(native)
        == len(set(p["layouts"]))
        == len(p["layouts"])
        == len(data["client"])
        == n
    )
    assert [r["layout_id"] for r in native] == p["development_ids"] == list(range(n))
    assert len(data["jobs"]) == len(data["policy"])
    if "interruption" in data:
        from .partial import verify

        verify(data, root)
    results = []
    for i, start, parts, messages in split(data):
        jobs = data["jobs"][start : start + len(parts)]
        for j, part in enumerate(parts):
            check_part(part, streaming=True)
            if root is not None:
                from .replay import replay

                kwargs = {}
                if rapid:
                    from rua_rapid.controller import Controller
                    from rua_spancheck.planner import decide

                    kwargs.update(controller=Controller, planner=decide)
                replay(
                    root / data["label"] / f"{start + j:03d}",
                    part,
                    jobs=jobs[j],
                    **kwargs,
                )
        results.append(
            analyse_live(i, parts, messages, jobs, native[i], frame_trigger=rapid)
        )
    return results
