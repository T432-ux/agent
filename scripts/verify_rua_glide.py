"""Audit each point of contact and reproduce the public policy from its sensor stream."""

from collections import Counter, deque
from hashlib import sha256
import json
import math
import re
import sys

from rua_dojo.protocol import read, ROOT, files, PINS, REV
from rua_dojo.records import slots, capture as episode
from rua_glide.protocol import sources
from rua_span.protocol import sources as span_sources
from rua_steer.protocol import sources as steer_sources
from rua_sight.protocol import sources as sight_sources
import rua_wrist_spacing as wrist
from rua_intervention_report import run_report
from rua_revision import checkpoint
from verify_rua_dojo import (
    CAMERAS,
    channels,
    check_placement,
    check_result,
    check_resume,
)
from verify_rua_stream import ms, stats

REPORT = ROOT / "docs/agent-rua/dojo/glide"


def capture(root, bench, name):
    folder = root / name
    assert re.fullmatch("[a-z0-9-]+", name)
    study = read(folder / "protocol.json")
    p = study["protocol"]
    run = (folder / "run_id").read_text().strip()
    assert re.fullmatch(r"[A-Za-z0-9_-]+", run)
    assert re.fullmatch(r"\w+", p["task"]) and p["seed"] in (0, 1, 2)
    assert read(folder / "bound.json")["profile"] == p["profile"]
    assert read(root / (name + "-placement.json")) == p["tensor_placement"]
    assert p["adapter"] in (
        "AgentGlide",
        "AgentSpan",
        "AgentSteer",
        "AgentSight",
        "AgentTap",
        "AgentPulse",
        "AgentPanel",
        "AgentSurface",
        "AgentFusion",
        "AgentSurvey",
        "AgentLayout",
        "AgentReadback",
        "AgentUncover",
        "AgentCompose",
        "AgentRequests",
        "AgentAnchor",
        "AgentAnchorRequests",
        "AgentTurns",
        "AgentTurnsRequests",
        "AgentPending",
        "AgentReentry",
        "AgentButtonVeto",
        "AgentUpright",
        "AgentRecall",
        "AgentVantage",
    )
    result = (
        bench
        / "eval_result/RoboDojo"
        / p["task"]
        / p["adapter"]
        / "arx_x5"
        / f"{p['seed']}_{p['profile']}"
        / run
        / "_result.json"
    )
    history = None
    if (folder / "continuation.json").is_file():
        history = read(folder / "continuation.json")
        assert history["run"] == run
    raw = [episode(f) for f in slots(folder)]
    tips = [wrist.observations(r, folder / f"{i:03d}") for i, r in enumerate(raw)]
    return [name, study, read(result), raw, history, tips]


def canonical(events):
    return [{k: v for k, v in e.items() if k != "elapsed_ms"} for e in events]


def replay(
    folder,
    model,
    rows,
    *,
    span=False,
    steer=False,
    sight=False,
    tap=False,
    pulse=False,
    panel=False,
    surface=False,
    fusion=False,
    survey=False,
    layout=False,
    readback=False,
    uncover=False,
    compose=False,
    anchor=False,
    turns=False,
    reentry=False,
    button_veto=False,
    upright=False,
    recall=False,
    revoked=False,
    vantage=False,
):
    sys.path[:0] = [
        str(ROOT / p) for p in ("src", "scripts/rua_stream", "scripts/rua_transfer")
    ]
    import numpy as np
    import cv2

    assert (
        span
        + steer
        + sight
        + tap
        + pulse
        + panel
        + surface
        + fusion
        + survey
        + layout
        + readback
        + uncover
        + compose
        + anchor
        + turns
        + reentry
        + button_veto
        + upright
        + recall
        + vantage
        <= 1
    )
    assert not revoked or recall
    if vantage:
        from rua_vantage_replay import replay as verify_vantage

        return verify_vantage(folder, model, rows)
    button_veto = button_veto or upright
    turns = turns or reentry or button_veto or recall
    anchor = anchor or turns
    compose = compose or anchor
    uncover = uncover or compose
    readback = readback or uncover
    layout = layout or readback
    survey = survey or layout
    surface = surface or survey or fusion
    if surface or panel:
        if survey:
            from rua_survey.selection import packet as identify

            if layout:
                if turns:
                    if upright:
                        from rua_upright.controller import Controller
                    elif recall:
                        from rua_recall.controller import Controller
                    elif button_veto:
                        from rua_button_veto.controller import Controller
                    elif reentry:
                        from rua_reentry.controller import Controller
                    else:
                        from rua_turns.controller import Controller
                    if button_veto:
                        from rua_button_veto.panel import goal_packet
                    else:
                        from rua_options.menu import goal_packet
                elif anchor:
                    from rua_anchor.controller import Controller
                    from rua_anchor.menu import goal_packet
                elif compose:
                    from rua_compose.controller import Controller
                    from rua_compose.menu import goal_packet
                elif uncover:
                    from rua_uncover.controller import Controller
                else:
                    from rua_layout.controller import Controller
                if not compose:
                    from rua_layout.menu import goal_packet, review_packet
            else:
                from rua_survey.controller import Controller
        elif fusion:
            from rua_fusion.controller import Controller
        elif surface:
            from rua_surface.controller import Controller
        else:
            from rua_panel.controller import Controller
        from rua_panel.menu import key_packet as taps
        from rua_pulse.review import request as scope_request
    elif pulse:
        from rua_pulse.controller import Controller
        from rua_tap.menu import packet as taps
        from rua_pulse.review import request as scope_request
    elif tap:
        from rua_tap.controller import Controller
        from rua_tap.menu import packet as taps
    elif sight:
        from rua_sight.controller import Controller
    elif steer:
        from rua_steer.controller import Controller
    elif span:
        from rua_span.controller import Controller
    else:
        from rua_glide.controller import Controller
    if surface or panel:
        if button_veto:
            from rua_button_veto.panel import packet
        elif anchor:
            from rua_anchor.menu import packet
        elif compose:
            from rua_compose.menu import packet
        elif layout:
            from rua_layout.menu import packet
        else:
            from rua_panel.menu import packet

        if surface:
            from rua_surface.menu import packet as grasp
        else:
            from rua_dojo_follow.controls import packet as grasp
    else:
        from rua_glide.menu import packet
        from rua_dojo.intent import packet as grasp
    from rua_dojo.agent import serial

    cv2.setNumThreads(1)
    q = deque(
        (ev["event"], ev["response"])
        for row in rows
        for ev in row["events"]
        if ev["event"] in ("select", "decision", "review", "keys", "approval")
    )

    reviews = deque()

    def scope(*args):
        body = scope_request(*args)
        reply = reviews.popleft()
        buf = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        assert sha256(buf).hexdigest() == reply["request_sha256"]
        return reply

    def verify_goal(*args):
        kind, reply = q.popleft()
        assert kind == "approval"
        if readback:
            if button_veto:
                from rua_button_veto.panel import check
            elif turns:
                from rua_turns.priority import check
            elif anchor:
                from rua_anchor.menu import check
            elif compose:
                from rua_compose.menu import check
            else:
                from rua_readback.validate import check

            check(*args, reply)
            return reply
        body = review_packet(*args)
        raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        assert sha256(raw).hexdigest() == reply["request_sha256"]
        return reply

    def answer(label, pair):
        body, pic = pair
        kind, reply = q.popleft()
        assert kind == label
        assert pic == reply["image_sha256"]
        b = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        assert sha256(b).hexdigest() == reply["request_sha256"]
        if (pulse or panel or surface) and label == "keys" and "review" in reply:
            reply = dict(reply)
            reviews.append(reply.pop("review"))
            reply["text"] = reply.pop("proposal")
        return reply

    class Reproduction(Controller):
        def sample(self, obs):
            assert obs["vision"] and rows[self.t]["saved"]
            self.snapshots.add(self.t)

        def record(self, row):
            x = json.loads(json.dumps(row, default=serial, allow_nan=False))
            y = rows[self.t]
            for k in (
                "tick",
                "phase",
                "instruction",
                "saved",
                "state",
                "action",
                "terminal",
            ):
                assert x[k] == y[k], (folder, self.t, k)
            assert canonical(x["events"]) == canonical(y["events"]), (
                folder,
                self.t,
                x["events"],
            )
            if y["saved"]:
                assert x["images"] == y["images"]

    robot = Reproduction(
        model,
        folder,
        **(dict(revoked=lambda: revoked) if recall else {}),
        **(
            dict(choose_controls=lambda *args: answer("keys", taps(*args)))
            if tap or pulse or panel or surface
            else {}
        ),
        **(dict(review_scope=scope) if pulse or panel or surface else {}),
        **(
            dict(identify=lambda *args: answer("decision", identify(*args)))
            if survey
            else {}
        ),
        **(
            dict(
                assign=lambda *args: answer("decision", goal_packet(*args)),
                authorize=verify_goal,
            )
            if layout
            else {}
        ),
        select=lambda *args: answer("select", packet(*args)),
        decide=lambda *args: answer("decision", grasp(*args)),
        reconsider=lambda *args: answer(
            "review", grasp(*args, style="review" if panel or surface else "tags")
        ),
    )
    for r in rows:
        vision = {}
        if r["saved"]:
            with np.load(
                folder / f"rgb-{r['tick']:04d}.npz", allow_pickle=False
            ) as data:
                assert set(data.files) == CAMERAS
                for k in CAMERAS:
                    image = data[k]
                    assert image.shape == (480, 640, 3) and image.dtype == np.uint8
                    vision[k] = dict(color=image)
        robot.step(dict(instruction=r["instruction"], state=r["state"], vision=vision))
    assert not q and not reviews


def check_path(e, view):
    """Validate guided path geometry without importing a numerical runtime."""
    line = e["path"]
    assert len(line) == e["ticks"] + 1 and 6 <= e["ticks"] <= 101
    assert e["start"] == line[0][:2] and e["end"] == line[-1][:2]
    assert all(len(q) == 3 and all(math.isfinite(v) for v in q) for q in line)
    assert all(abs(x) <= 0.56 and abs(y) <= 0.315 for x, y, _ in line)
    for a, b in zip(line, line[1:]):
        assert math.dist(a[:2], b[:2]) < 0.009
        assert abs(math.remainder(a[2] - b[2], 2 * math.pi)) <= 0.065001
    assert -2.96 <= e["roll"] <= 2.96 and type(e["forward"]) is bool
    assert e["trim"] in ("along", "cross") if "trim" in e else len(e["planes"]) == 2
    if e.get("trim") == "cross":
        assert e["span"] == 0.0025
    else:
        assert 0.017 <= e["span"] <= 0.03701
    assert math.isclose(
        e["grip"], (e["span"] - 0.0023 + 0.010) / 0.054, abs_tol=1.0e-10
    )
    assert 0.0 < e["grip"] < 1.0 and 0.005 <= e["depth"] <= 0.011
    assert 1 <= len(e["legs"]) <= 3 and abs(e["slip"]) <= 0.0950001
    assert 0 < e["checked"] <= e["candidates"] and 0.056 <= e["radius"] <= 0.165
    assert (
        math.dist(
            e["residual"],
            [
                e["prediction"][0] - view["pad"][0],
                e["prediction"][1] - view["pad"][1],
                e["predicted_yaw"],
            ],
        )
        < 1.0e-10
    )
    # A fixed pair lies on the selected plane at the end of each leg.
    plane = e["planes"][0 if e["forward"] or len(e["planes"]) == 1 else 1]
    for q, center, offset in [
        (line[0], view["center"], 0.014),
        (line[-1], e["prediction"], 0.0),
    ]:
        depth = plane - e["depth"] - offset
        expect = [
            center[0] + depth * math.cos(q[2]),
            center[1] + depth * math.sin(q[2]),
        ]
        assert math.dist(q[:2], expect) < 1.0e-9


def check_watch(plan, seq, records, complete, mode="bend"):
    """Recompute the response and accumulated displacement from each saved view."""
    from rua_sight.adapt import Response, progress, stage, update

    count = seq.count("slide")
    if "trim" in plan or not count:
        assert not records
        return False
    start = plan["tick"] + seq.index("slide")
    assert seq[seq.index("slide") : seq.index("slide") + count] == ["slide"] * count
    expected = list(range(6, count, 4))
    if records and records[-1]["index"] == count:
        assert (count - 6) % 4 == 0 and count < plan["ticks"]
        assert records[-1]["leave"] or not complete
        expected.append(count)
    assert [r["index"] for r in records] == expected
    cmd = Response()
    step, offset = 0, 0.0
    for w in records:
        i = w["index"]
        assert w["tick"] == start + i and w["elapsed_ms"] > 0
        while step < i:
            offset = progress(offset, cmd.target_mm)
            step += 1
        assert offset == w["offset_mm"]
        contact = w["contact"]
        assert contact["status"] in ("edge", "seen", "lost", "unknown")
        if contact["status"] != "edge":
            assert contact["area"] > 0 and contact["colour"] >= 0
        if contact["status"] in ("seen", "lost"):
            assert 0 <= contact["covered"] <= contact["colour"]
            assert ("seen" == contact["status"]) == (
                contact["covered"] >= 0.7 * contact["colour"]
            )
            assert contact["turn"] in (0.0, -0.10, 0.10, -0.22, 0.22)
            assert len(contact["pixels"]) == 2 and all(
                type(v) is int and abs(v) <= 14 for v in contact["pixels"]
            )
            assert all(
                math.isfinite(contact[k]) for k in ("gain", "along_mm", "cross_mm")
            )
        cmd = update(cmd, contact, stage(plan, i, mode), plan["ticks"] - i)
        assert cmd.target_mm == w["aim_mm"] and abs(cmd.target_mm) <= 13
        assert cmd.release is w["leave"]
        if cmd.release:
            assert count == i and "settle" not in seq and w is records[-1]
    return cmd.release


def check_trace(rows, *, span=False, steer=False, sight=False):
    assert span + steer + sight <= 1
    steer = steer or sight
    previous = 0
    actions = []
    events = []
    assert rows and rows[0]["saved"]
    for i, r in enumerate(rows):
        assert i == r["tick"] and previous <= r["started"] <= r["decided"] <= r["done"]
        previous = r["done"]
        assert r["instruction"] == rows[0]["instruction"] and r["instruction"].strip()
        assert r["images"].keys() == CAMERAS
        assert all(re.fullmatch("[a-f0-9]{64}", h) for h in r["images"].values())
        channels(r["state"], observed=True)
        if r["terminal"] is None:
            a = r["action"]
            channels(a, observed=False)
            delta = []
            for side in ("left", "right"):
                k = side + "_arm_joint_state"
                delta.append(
                    max(abs(u - v) for u, v in zip(a[k], r["state"][k], strict=True))
                )
            assert min(delta) < 1e-7 and max(delta) <= 0.1250001
            actions.append(r["phase"])
        else:
            assert (
                i + 1 == len(rows)
                and r["terminal"] in ("stopped", "finished")
                and r["action"] is None
            )
        assert r["saved"] or (
            i > 0
            and rows[i - 1]["phase"] == r["phase"]
            and not r["terminal"]
            and not r["events"]
        )
        for e in r["events"]:
            assert e["tick"] == i
            if e["event"] in ("select", "decision", "review"):
                q = e["response"]
                assert (
                    i == 0
                    and r["started"]
                    <= q["sent"]
                    <= q["first"]
                    <= q["end"]
                    <= r["decided"]
                )
                assert q["input_tokens"] > 0 and 0 < q["output_tokens"] <= 14
                assert all(
                    re.fullmatch("[a-f0-9]{64}", q[k])
                    for k in ("image_sha256", "request_sha256")
                )
            events.append(e)
    assert (
        events[0]["event"] == "select"
        and sum(e["event"] == "select" for e in events) == 1
    )
    reply = events[0]["response"]
    label = reply["text"]
    assert label in ("P", "G", "X")
    if label == "X":
        assert not actions
    measurements = []
    strikes = []
    watches = [e for e in events if e["event"] == "watch"]
    assert (sight and label == "P") or not watches
    checked = 0
    for j, e in enumerate(events):
        if e["event"] == "measure":
            assert e["elapsed_ms"] > 0 and 0.009 <= e["height"] <= 0.060
            assert 0.77 <= e["agreement"] <= 1 and e["agreement"] - e["rival"] >= 0.017
            assert (
                math.dist(
                    e["gap"],
                    [p - c for p, c in zip(e["pad"], e["center"], strict=True)],
                )
                < 1e-8
            )
            if measurements:
                assert (
                    e["pad"] == measurements[0]["pad"]
                    and e["height"] == measurements[0]["height"]
                )
            measurements.append(e)
        if e["event"] == "propose":
            assert (
                events[j - 1]["event"] == "measure"
                and e["tick"] == measurements[-1]["tick"]
            )
            assert e["side"] in ("left", "right")
            if steer:
                check_path(e, measurements[-1])
            else:
                assert 1 <= e["ticks"] <= 62
                assert math.isclose(math.dist(e["start"], e["end"]), e["ticks"] * 0.005)
            assert e["elapsed_ms"] > 0 and e["candidates"] > 0
            strikes.append(e)
    if label == "P":
        assert len(strikes) <= 7 and actions[:1] == ["park"]
        assert set(actions) <= {
            "park",
            "above",
            "lower",
            "slide",
            "settle",
            "separate",
            "rise",
            "reveal",
            "return",
        }
        for k, e in enumerate(strikes):
            t = e["tick"]
            stop = (
                measurements[k + 1]["tick"]
                if k + 1 < len(measurements)
                else len(actions)
            )
            seq = actions[t:stop]
            # Independent inverse of the public scalar range for a 12.32 mm slide.
            requested = (0.01232 + 0.010) / 0.054 if span else 0.28
            if steer:
                requested = e["grip"]
            actuator = e["side"] + "_ee_joint_state"
            for row in rows[t:stop]:
                if row["phase"] in wrist.PHASES and row["action"] is not None:
                    assert math.isclose(
                        row["action"][actuator][0], requested, abs_tol=1e-10
                    )
            actual = seq.count("slide")
            assert actual <= e["ticks"]
            complete = stop < len(actions) or rows[-1]["terminal"] == "finished"
            released = False
            if sight:
                local = [a for a in watches if t <= a["tick"] <= stop]
                checked += len(local)
                released = check_watch(e, seq, local, complete)
            if complete:
                assert (actual == e["ticks"] or released) and "reveal" in seq
                assert (
                    seq.index("above")
                    < seq.index("lower")
                    < seq.index("slide")
                    < seq.index("separate")
                    < seq.index("rise")
                    < seq.index("reveal")
                )
        assert checked == len(watches)
        assert len(measurements) <= len(strikes) + 1
        assert actions.count("slide") <= sum(s["ticks"] for s in strikes)
    else:
        assert not measurements and not strikes
    terminal = rows[-1]["terminal"]
    claimed = terminal == "finished"
    if claimed and label == "P":
        assert events[-1]["event"] == "finish_slide" and actions[-1] == "return"
        assert len(measurements) == len(strikes) + 1
        assert (
            math.hypot(*measurements[-1]["gap"]) <= 0.0055
            and abs(measurements[-1]["turn"]) <= 0.102
        )
        for side in ("left", "right"):
            k = side + "_arm_joint_state"
            assert (
                max(
                    abs(a - b)
                    for a, b in zip(
                        rows[0]["state"][k], rows[-1]["state"][k], strict=True
                    )
                )
                <= 0.035
            )
    reason = [e["reason"] for e in events if e["event"] == "reason"]
    if terminal == "stopped":
        assert reason
    return dict(
        selection=label,
        instruction=rows[0]["instruction"],
        model_ms=ms(reply["end"] - reply["sent"]),
        input_sha=reply["image_sha256"],
        steps=len(actions),
        status=terminal or "environment_end",
        reason=reason[-1] if reason else None,
        views=measurements,
        plans=strikes,
        slides=actions.count("slide"),
        **(dict(watches=watches) if sight else {}),
        claimed=claimed,
    )


def discrepancies(row):
    """Compare predicted offsets to the next RGB measurement, never to rewards."""
    for p, a, b in zip(row["plans"], row["views"], row["views"][1:]):
        x, y, turn = p["residual"]
        # Preview stores object minus mark. Observations store mark minus object.
        angle = math.remainder(turn + b["turn"], 2 * math.pi)
        yield dict(
            location_mm=1000 * math.hypot(x + b["gap"][0], y + b["gap"][1]),
            heading_deg=abs(math.degrees(angle)),
            nearer=math.hypot(*b["gap"]) < math.hypot(*a["gap"]),
            straighter=abs(b["turn"]) < abs(a["turn"]),
        )


def totals(rows):
    completed = [d for r in rows for d in discrepancies(r)]
    return dict(
        n=len(rows),
        feedback=dict(
            measured_after_contact=len(completed),
            position_error_mm=stats(r["location_mm"] for r in completed),
            heading_error_deg=stats(r["heading_deg"] for r in completed),
            nearer=sum(r["nearer"] for r in completed),
            straighter=sum(r["straighter"] for r in completed),
        ),
        native=sum(r["native"] for r in rows),
        selection=dict(Counter(r["selection"] for r in rows)),
        contact_attempt=sum(r["slides"] > 0 for r in rows),
        measured=sum(bool(r["views"]) for r in rows),
        false_confirmation=sum(r["claimed"] and not r["native"] for r in rows),
        progress=sum(r["score"] for r in rows),
        steps=stats(r["steps"] for r in rows),
        status=dict(Counter(r["status"] for r in rows)),
        model_ms=stats(r["model_ms"] for r in rows),
        fit_ms=stats(x["elapsed_ms"] for r in rows for x in r["views"]),
        plan_ms=stats(x["elapsed_ms"] for r in rows for x in r["plans"]),
        **(
            dict(
                watch_ms=stats(x["elapsed_ms"] for r in rows for x in r["watches"]),
                watch_count=sum(len(r["watches"]) for r in rows),
                changes=sum(
                    any(x["aim_mm"] != x["offset_mm"] for x in r["watches"])
                    for r in rows
                ),
                withdrawals=sum(sum(x["leave"] for x in r["watches"]) for r in rows),
            )
            if rows and "watches" in rows[0]
            else {}
        ),
    )


def grade(data, root):
    name, study, official, raw, history, tips = data
    p = study["protocol"]
    span = p["adapter"] == "AgentSpan"
    steer = p["adapter"] == "AgentSteer"
    sight = p["adapter"] == "AgentSight"
    if sight:
        assert p["schema"] == "rua-sight-1"
        policy_files = sight_sources()
    elif steer:
        assert p["schema"] == "rua-steer-1"
        policy_files = steer_sources()
    elif span:
        assert p["schema"] == "rua-span-1"
        policy_files = span_sources()
    else:
        assert p["schema"] == "rua-glide-1" and p["adapter"] == "AgentGlide"
        policy_files = sources()
    assert (
        p["repos"] == PINS
        and p["assets"] == REV
        and p["sources"] == (files() | policy_files)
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
    results = check_result(official)
    restarts = []
    if history is not None:
        assert not history["runtime"]
        restarts = check_resume(history, p, official, raw)
    n = len(p["layouts"])
    assert len(tips) == n
    assert n == len(raw) == len(set(p["layouts"]))
    assert [r["layout_id"] for r in results] == list(range(n))
    assert (
        p["development_ids"] == list(range(len(p["development_ids"])))
        and len(p["development_ids"]) <= n
    )
    rows = []
    for i, (r, v) in enumerate(zip(raw, results, strict=True)):
        assert "error" not in v
        q = check_trace(r, span=span, steer=steer, sight=sight)
        q["wrist"] = wrist.inspect(r, tips[i])
        if root is not None:
            folder = root / name / f"{i:03d}"
            assert wrist.observations(r, folder) == tips[i]
            replay(folder, p["profile"], r, span=span, steer=steer, sight=sight)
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


def compare(results, plans, pairs):
    out = {}
    for a, b in pairs:
        one, two = plans[a], plans[b]
        assert (one["adapter"], two["adapter"]) in (
            ("AgentGlide", "AgentSpan"),
            ("AgentSpan", "AgentSteer"),
            ("AgentSteer", "AgentSight"),
        )
        different = {"schema", "adapter", "sources", "control_change"}
        assert {k: v for k, v in one.items() if k not in different} == {
            k: v for k, v in two.items() if k not in different
        }
        assert all(two["sources"][k] == v for k, v in one["sources"].items())
        x, y = results[a]["rows"], results[b]["rows"]
        assert all(
            (i["layout"], i["instruction"], i["dev"])
            == (j["layout"], j["instruction"], j["dev"])
            for i, j in zip(x, y, strict=True)
        )

        def ids(pred):
            return [i["layout"] for i, j in zip(x, y, strict=True) if pred(i, j)]

        key = f"{a} -> {b}"
        assert key not in out
        out[key] = dict(
            improved=ids(lambda i, j: not i["native"] and j["native"]),
            regressed=ids(lambda i, j: i["native"] and not j["native"]),
            same_model_image=ids(lambda i, j: i["input_sha"] == j["input_sha"]),
            same_selection=ids(lambda i, j: i["selection"] == j["selection"]),
        )
    return out


if __name__ == "__main__":
    run_report(
        __doc__,
        REPORT,
        "episodes.jsonl.xz",
        "study.json",
        capture,
        grade,
        compare,
        (
            "n",
            "native",
            "selection",
            "measured",
            "contact_attempt",
            "false_confirmation",
            "status",
        ),
    )
