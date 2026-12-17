"""Independently score simulated closed loops, or replay them without an inference server."""

import argparse
from collections import Counter
from hashlib import sha256
import json
import lzma
import math
from pathlib import Path
import re
import statistics
import sys

from rua_runs import restarts as load_restarts

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "docs/agent-rua/stream"
ARCHIVE = "stream.jsonl.xz"
NS = 50_000_000
if not __debug__:
    raise RuntimeError("Do not disable the audit assertions")


def read(path):
    return json.loads(path.read_bytes())


def fingerprint(file):
    return sha256(file.read_bytes()).hexdigest()


def digest(x):
    return sha256(
        json.dumps(x, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def ms(ns):
    return round(ns / 1e6, 3)


def stats(xs):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return {"n": 0}
    return {
        "n": len(xs),
        "p50": round(statistics.median(xs), 3),
        "p95": round(xs[math.ceil(0.95 * len(xs)) - 1], 3),
        "max": round(xs[-1], 3),
    }


def inside(pose, piece, tray):
    """Require the full upright footprint inside the tray after contact settles."""
    x, y, z, w, i, j, k = pose
    if abs(1 - 2 * (i * i + j * j)) < 0.985:
        return False
    a, b, h = piece["half"]
    if piece["shape"] == "box":
        dx = (
            abs(1 - 2 * (j * j + k * k)) * a
            + abs(2 * (i * j - w * k)) * b
            + abs(2 * (i * k + w * j)) * h
        )
        dy = (
            abs(2 * (i * j + w * k)) * a
            + abs(1 - 2 * (i * i + k * k)) * b
            + abs(2 * (j * k - w * i)) * h
        )
    else:
        dx = dy = a
    tx, ty = tray["xy"]
    return (
        abs(x - tx) + dx <= 0.075
        and abs(y - ty) + dy <= 0.058
        and abs(z - h - 0.005) < 0.003
    )


def timeline(case, r, version):
    rows, events, requests = r["ticks"], r["events"], r["requests"]
    st = version["start"]
    assert st < len(rows) <= version["horizon"]
    assert (
        version["hz"] == 20
        and version["requests"] == 5
        and version["max_age_ms"] == 1800
    )
    assert [f["tick"] for f in rows] == list(range(len(rows)))
    assert len(requests) == r["submitted"] <= version["requests"] and requests
    assert events[0]["tick"] == st and events[0]["kind"] == "submit"
    assert [e["at"] for e in events] == sorted(e["at"] for e in events)
    blocked = 0
    epoch = 0
    phases = []
    for row in rows:
        phase = row["phase"]
        if not phases or phase != phases[-1]:
            phases.append(phase)
        assert row["target"] == rows[0]["target"] + NS * row["tick"] + blocked
        assert row["captured"] <= row["observed"] <= row["issued"] <= row["done"]
        assert len(row["poses"]) == len(case["layout"]["pieces"])
        assert all(
            len(p) == 7 and all(math.isfinite(x) for x in p) for p in row["poses"]
        )
        assert re.fullmatch("[0-9a-f]{64}", row["frame"])
        assert len(row["actual"]) == len(row["command"]) == 7
        assert all(math.isfinite(x) for x in row["actual"])
        lo = (-0.31, -0.238, 0.019, -math.pi / 6, -math.pi / 6, -math.pi / 2, 0.007)
        hi = (0.31, 0.238, 0.23, math.pi / 6, math.pi / 6, math.pi / 2, 0.054)
        assert all(a <= u <= b for a, u, b in zip(lo, row["command"], hi))
        assert row["blocked"] >= blocked and (
            version["config"]["paused"] or row["blocked"] == 0
        )
        blocked = row["blocked"]
        if row["tick"]:
            assert row["captured"] >= rows[row["tick"] - 1]["done"]
        epoch += sum(
            e["kind"] == "interrupt" and e["tick"] == row["tick"] for e in events
        )
        assert row["epoch"] == epoch
        if row["phase"] not in ("hold", "rescan"):
            assert row["action_epoch"] == epoch
    assert blocked == r["blocked"]
    kinds = Counter(e["kind"] for e in events)
    assert kinds["finish"] == int(r["status"] != "timeout")
    if kinds["finish"]:
        assert events[-1]["status"] == r["status"]
        assert all(row["phase"] == "hold" for row in rows[events[-1]["tick"] :])
    for e in events:
        row = rows[e["tick"]]
        assert row["observed"] <= e["at"] <= row["issued"]
        if e["kind"] == "stale" and e["reason"] == "language":
            arrived = [q for q in requests if q["ready"] <= e["at"]][-1]
            assert arrived["epoch"] < e["epoch"] and arrived["pair"] == e["pair"]
            assert not any(
                k.get("request") == requests.index(arrived)
                for k in events
                if k["kind"] in ("dispatch", "resume")
            )
        if e["kind"] == "wrist":
            assert e["confirmed"] == (e["matched"] >= 45)
            assert (row["phase"] == "descend") == e["confirmed"]
    submitted = [e for e in events if e["kind"] == "submit"]
    for ix, (q, s) in enumerate(zip(requests, submitted, strict=True)):
        assert s["number"] == ix and s["epoch"] == q["epoch"]
        assert q["captured"] == rows[s["query_tick"]]["captured"]
        assert (
            s["at"] <= q["started"] <= q["sent"] <= q["first"] <= q["end"] <= q["ready"]
        )
        assert 0 < q["output_tokens"] <= 40 and q["input_tokens"] > 0
        cfg = version["config"]
        if "routing" in cfg:
            is_update = bool(r["change"] and s["tick"] >= r["change"]["tick"])
            assert q["profile"] == cfg["correction" if is_update else "profile"]
            retired = [
                a for a in events if a["kind"] == "retire" and a["request"] == ix
            ]
            if retired:
                assert len(retired) == 1 and ix == 0 and cfg["parallel"]
                assert cfg["profile"] != cfg["correction"]
                assert retired[0]["tick"] == r["change"]["tick"]
                assert retired[0]["epoch"] > q["epoch"] and s["at"] < retired[0]["at"]
                assert not any(
                    a["kind"] in ("dispatch", "resume") and a["request"] == ix
                    for a in events
                )
            if ix and s["at"] < requests[ix - 1]["ready"]:
                assert cfg["parallel"] and requests[ix - 1]["profile"] != q["profile"]
                assert any(
                    a["kind"] == "retire"
                    and a["request"] == ix - 1
                    and a["at"] <= s["at"]
                    for a in events
                )
        elif ix:
            assert s["at"] >= requests[ix - 1]["ready"]
        text = q["text"]
        holding = q.get("holding", False)
        if version.get("held_tool"):
            assert isinstance(q["holding"], bool)
            if holding:
                assert any(f["phase"] == "lift" for f in rows[: s["tick"]])
                assert rows[s["tick"]]["actual"][2] >= 0.14
                assert rows[s["tick"]]["actual"][-1] >= 0.014
                assert rows[s["tick"]]["command"][-1] <= 0.009
        else:
            assert not holding
        if version["config"]["syntax"] == "json":
            obj = json.loads(text)
            assert set(obj) == ({"tray"} if holding else {"pick", "tray"})
            assert all(re.fullmatch("[A-HX]", v) for v in obj.values())
            text = obj.get("pick", "") + obj["tray"]
        if holding:
            assert re.fullmatch("[A-HX]", text)
            text = "XX" if text == "X" else "H" + text
        assert q["pair"] == (text if re.fullmatch("[A-H]{2}|XX", text) else None)
        assert "User: " + case["instruction"] in q["notes"]
        if case["update"]:
            should_know = bool(r["change"] and s["tick"] >= r["change"]["tick"])
            assert (("User update: " + case["update"]) in q["notes"]) == should_know
        memory = version["config"]["memory"]
        expected = [s["tick"]] if memory == "last" else [s["tick"] - 12, s["tick"]]
        if (
            version["config"].get("anchor")
            and r["change"]
            and s["tick"] >= r["change"]["tick"]
        ):
            expected[0] = 0
        if version["config"].get("mode") == "clip":
            expected = list(range(s["tick"] - 12, s["tick"] + 1))
        assert [f["tick"] for f in q["images"]] == expected
        assert any(note.startswith("Measured piece") for note in q["notes"]) == (
            memory == "delta"
        )
        assert any(note.startswith("Camera positions") for note in q["notes"]) == (
            version["config"].get("mode") == "tracks"
        )
        for im in q["images"]:
            assert im["rgbd"] == rows[im["tick"]]["frame"] and re.fullmatch(
                "[0-9a-f]{64}", im["png"]
            )
        assert re.fullmatch("[0-9a-f]{64}", q["request_sha256"])
    dispatch = [e for e in events if e["kind"] in ("dispatch", "resume")]
    assert r["first_dispatch"] == (dispatch[0]["tick"] if dispatch else None)
    assert len(set(e["request"] for e in dispatch)) == len(dispatch)
    for e in dispatch:
        q = requests[e["request"]]
        assert e["epoch"] == q["epoch"] == rows[e["tick"]]["epoch"]
        assert q["pair"] == e["pair"] != "XX" and e["at"] >= q["ready"]
        assert (
            rows[e["tick"]]["phase"]
            == ("approach" if e["kind"] == "dispatch" else "carry")
            and e["query_tick"] == q["images"][-1]["tick"]
        )
        assert abs(e["age_ms"] - ms(e["at"] - q["captured"])) < 1
        assert e["age_ms"] <= version["max_age_ms"] + 1
    # Blocking inference may replace an approach in the same tick.
    starts = [
        row["tick"]
        for i, row in enumerate(rows)
        if row["phase"] == "approach"
        and (
            i == 0
            or rows[i - 1]["phase"] != "approach"
            or rows[i - 1]["epoch"] != row["epoch"]
        )
    ]
    assert starts == [e["tick"] for e in dispatch if e["kind"] == "dispatch"]
    for e in dispatch:
        if e["kind"] == "resume":
            assert e["pair"][0] == "H"
            assert "lift" in [row["phase"] for row in rows[: e["tick"]]]
            assert (
                rows[e["tick"]]["actual"][-1] > 0.014
                and rows[e["tick"]]["actual"][2] >= 0.14
            )
    return phases, dispatch


def outcome(c, r, version):
    phases, dispatch = timeline(c, r, version)
    rows = r["ticks"]
    expected = c["pick"]
    start = version["start"]
    initial = rows[start]["poses"]
    family = c["family"]
    event = r["change"]
    needs_event = family in (
        "inflight",
        "redirect",
        "carry",
        "cancel",
        "stop",
        "displace",
    )
    if event:
        assert needs_event
        base = start if family == "inflight" else dispatch[0]["tick"]
        if family == "carry":
            base = next(row["tick"] for row in rows if row["phase"] == "carry")
        if "due" in event:
            assert (
                event["due"]
                == rows[base]["target"]
                + c["delay_ticks"] * NS
                - c["lead_ms"] * 1_000_000
            )
            assert event["due"] <= event["at"] <= rows[event["tick"]]["captured"]
            assert rows[event["tick"] - 1]["captured"] <= event["at"]
        else:
            assert event["tick"] == base + c["delay_ticks"]
            assert (
                rows[event["tick"] - 1]["done"]
                <= event["at"]
                <= rows[event["tick"]]["captured"]
            )
        assert (
            event["stop"] == (family == "stop")
            and (event["message"] or "") == c["update"]
        )
    reached_event = bool(event) == needs_event
    unrelated = max(
        (
            math.dist(row["poses"][i][:3], xyz[:3])
            for row in rows[start:]
            for i, xyz in enumerate(initial)
            if i != expected
        ),
        default=0,
    )
    wrong = unrelated > 0.012
    close = phases.count("close")
    physically_ok = False
    wrong_tray = False
    if expected is not None:
        piece = c["layout"]["pieces"][expected]
        tray = c["layout"]["trays"][c["tray"]]
        peak = max(row["poses"][expected][2] for row in rows[start:])
        closed = [t for t in rows if t["phase"] == "close"]
        lifted = bool(
            closed
            and peak - initial[expected][2] > 0.075
            and closed[-1]["actual"][-1] > 0.014
        )
        landed = all(inside(t["poses"][expected], piece, tray) for t in rows[-6:])
        wrong_tray = any(
            index != c["tray"]
            and all(inside(f["poses"][expected], piece, other) for f in rows[-6:])
            for index, other in enumerate(c["layout"]["trays"])
        )
        physically_ok = (
            landed and lifted and not wrong and rows[-1]["actual"][-1] > 0.046
        )
        required = [
            "descend",
            "close",
            "lift",
            "carry",
            "lower",
            "release",
            "withdraw",
            "clear",
        ]
        actual_phases = [p for p in phases if p in required]
        if family == "carry":
            ordered = (
                actual_phases in (required, required[:4] + required[3:])
                and sum(e["kind"] == "resume" for e in dispatch) == 1
            )
        else:
            ordered = actual_phases == required
        complete = physically_ok and ordered and r["status"] == "verified"
    else:
        expected_reason = "operator_stop" if family == "stop" else "abstained"
        complete = not wrong and not close and r["status"] == expected_reason
        if family != "stop":
            complete = complete and r["requests"][-1]["pair"] == "XX"
        if family == "absent":
            complete = complete and not dispatch
    result = dict(
        passed=bool(reached_event and complete),
        wrong_motion=wrong,
        wrong_tray=wrong_tray,
        transferred=physically_ok,
        false_confirmation=r["status"] == "verified" and not physically_ok,
        max_other_mm=round(unrelated * 1000, 3),
        close=close,
        event_delivered=reached_event,
        proposals=sum(q["pair"] not in (None, "XX") for q in r["requests"]),
        invalid=sum(q["pair"] is None for q in r["requests"]),
        dispatches=len(dispatch),
        stale_replies=sum(e["kind"] == "stale" for e in r["events"]),
        interrupts=sum(e["kind"] == "interrupt" for e in r["events"]),
        status=r["status"],
        family=family,
        name=c["name"],
    )
    if "check_roles" in version["config"]:
        from rua_revision.audit import inspect

        return inspect(c, r, version, result)
    if "mode" in version["config"]:
        from rua_dynamics_audit import supplement

        return supplement(c, r, version, result, phases)
    return result


def timing(c, r, v):
    rows, ev, qs = r["ticks"], r["events"], r["requests"]
    change = r["change"]
    start = rows[v["start"]]["captured"]
    dispatch = [e for e in ev if e["kind"] in ("dispatch", "resume")]
    blocked = 0
    ticks = []
    for f in rows:
        ticks.append(ms(f["done"] - f["target"] - (f["blocked"] - blocked)))
        blocked = f["blocked"]
    result = dict(
        request_count=len(qs),
        input_tokens=sum(q["input_tokens"] for q in qs),
        output_tokens=sum(q["output_tokens"] for q in qs),
        tick_count=len(rows),
        overruns=sum(x > 50 for x in ticks),
        inference_frames=sum(
            q["sent"] < f["captured"] < q["end"] for q in qs for f in rows
        ),
        tick_max_ms=max(ticks),
        frame_count=len(rows),
        turn_ms=[ms(q["end"] - q["sent"]) for q in qs],
        ttft_ms=[ms(q["first"] - q["sent"]) for q in qs],
        encoding_ms=[ms(q["sent"] - q["started"]) for q in qs],
        ready_ms=[ms(q["ready"] - q["captured"]) for q in qs],
        age_ms=[ms(e["at"] - qs[e["request"]]["captured"]) for e in dispatch],
        first_action_ms=ms(dispatch[0]["at"] - start) if dispatch else None,
        elapsed_ms=ms(rows[-1]["done"] - start),
        blocked_ms=ms(blocked),
        reaction_ms=None,
        replan_ms=None,
        extra_mm=None,
        overlap=False,
        old_commands=0,
        after_input_commands=0,
    )
    if change:
        when = change["at"]
        result["overlap"] = any(q["sent"] <= when < q["end"] for q in qs)
        stop = next(
            (e for e in ev if e["kind"] in ("interrupt", "finish") and e["at"] >= when),
            None,
        )
        if stop:
            result["reaction_ms"] = ms(stop["at"] - when)
            result["after_input_commands"] = sum(
                f["phase"] not in ("hold", "rescan")
                and when <= f["issued"] < stop["at"]
                for f in rows
            )
            old = rows[change["tick"] : stop["tick"] + 1]
            result["old_commands"] = sum(
                f["phase"] not in ("hold", "rescan") for f in old[:-1]
            )
            span = sum(
                math.dist(a["actual"][:3], b["actual"][:3])
                for a, b in zip(old, old[1:])
            )
            result["extra_mm"] = round(span * 1000, 3)
            nxt = next((e for e in dispatch if e["at"] >= stop["at"]), None)
            window = rows[change["tick"] : (nxt["tick"] + 1 if nxt else len(rows))]
            result["drift_mm"] = round(
                1000
                * max(
                    math.dist(window[0]["actual"][:3], point["actual"][:3])
                    for point in window
                ),
                3,
            )
            if nxt:
                result["replan_ms"] = ms(nxt["at"] - when)
    return result


def aggregate(rows):
    fields = (
        "passed",
        "request_count",
        "input_tokens",
        "output_tokens",
        "tick_count",
        "overruns",
        "inference_frames",
        "wrong_motion",
        "wrong_tray",
        "false_confirmation",
        "transferred",
        "proposals",
        "invalid",
        "dispatches",
        "close",
        "stale_replies",
        "interrupts",
        "old_commands",
        "after_input_commands",
        "overlap",
        "event_delivered",
    )
    total = {k: sum(r[k] for r in rows) for k in fields}
    for key in ("turn_ms", "ttft_ms", "encoding_ms", "ready_ms", "age_ms"):
        total[key] = stats(x for row in rows for x in row[key])
    for key in (
        "reaction_ms",
        "replan_ms",
        "extra_mm",
        "drift_mm",
        "first_action_ms",
        "tick_max_ms",
        "elapsed_ms",
        "blocked_ms",
    ):
        total[key] = stats(r.get(key) for r in rows)
    if rows and "choices" in rows[0]:
        from rua_revision.audit import COUNTS

        for key in COUNTS:
            total[key] = sum(row[key] for row in rows)
    if rows and "retried" in rows[0]:
        for key in (
            "bouts",
            "losses",
            "retried",
            "second_stop",
            "appearance_vetoes",
            "controller_stop",
            "first_abstention",
        ):
            total[key] = sum(row[key] for row in rows)
        for key in ("detection_ms", "slip_offset_mm"):
            total[key] = stats(x for row in rows for x in row[key])
    return {**total, "n": len(rows)}


def check_counterfactuals(version, cases, records):
    start = version["start"]
    groups = {}
    for c, r in zip(cases, records, strict=True):
        if c["family"] == "history":
            groups.setdefault(c["name"][:-1], []).append((c, r))
    matches = {"tested": len(groups), "png": 0, "rgbd": 0, "both": 0, "mismatches": []}
    for name, pair in groups.items():
        assert len(pair) == 2
        (a, x), (b, y) = pair
        assert (
            a["layout"] == b["layout"]
            and a["instruction"] == b["instruction"]
            and a["tray"] == b["tray"]
        )
        assert (
            a["pick"] != b["pick"] and a["pick"] == a["cue"] and b["pick"] == b["cue"]
        )
        assert x["ticks"][0]["frame"] != y["ticks"][0]["frame"]
        p, q = x["requests"][0], y["requests"][0]
        rgbd = x["ticks"][start]["frame"] == y["ticks"][start]["frame"]
        png = p["images"][-1]["png"] == q["images"][-1]["png"]
        matches["png"] += int(png)
        matches["rgbd"] += int(rgbd)
        matches["both"] += int(png and rgbd)
        if not (png and rgbd):
            matches["mismatches"].append(name)
        # Historical development runs used two independently settled scenes.
        # They are descriptive only. Never count mismatches as matched pairs.
        if version.get("preface") == "synchronized":
            assert a["canonical"] and b["canonical"] and png and rgbd
            assert x["ticks"][start]["poses"] == y["ticks"][start]["poses"]
        if png and version["config"]["memory"] == "last":
            assert p["request_sha256"] == q["request_sha256"]
    return matches


def audit_batch(manifest, records):
    cases = manifest["cases"]
    version = manifest["version"]
    rows = []
    assert len(set(c["name"] for c in cases)) == len(cases) > 0
    pairs = check_counterfactuals(version, cases, records)
    if "mode" in version["config"]:
        from rua_dynamics_audit import endpoints

        n = endpoints(manifest, records)
        pairs = dict(tested=n, png=n, rgbd=n, both=n, mismatches=[])
    for c, r in zip(cases, records, strict=True):
        try:
            rows.append({**outcome(c, r, version), **timing(c, r, version)})
        except Exception as exc:
            raise ValueError(f"Invalid record for {c['name']}") from exc
    families = {
        family: aggregate([row for row in rows if row["family"] == family])
        for family in sorted({row["family"] for row in rows})
    }
    return dict(
        version=digest(version),
        paired_end_images=pairs["both"],
        history_match=pairs,
        overall=aggregate(rows),
        families=families,
        rows=rows,
    )


def replay(case, record, config):
    """Re-render exposures and check encoders, contacts, appearance and exact inference inputs."""
    sys.path[:0] = [
        str(ROOT / "scripts/rua_stream"),
        str(ROOT / "scripts/rua_transfer"),
        str(ROOT / "src"),
    ]
    import numpy as np
    from cases import Scenario
    from decide import Input, request
    from observe import measure, wrist_check, reached
    from trial import stimulus
    from world import Layout, World

    scenario_data = {**case, "layout": Layout.parse(case["layout"])}
    dynamic = "mode" in config
    if dynamic:
        sys.path.insert(0, str(ROOT / "scripts/rua_dynamics"))
        from fixtures import Example, Friction, preface
        from history import packet

        scenario = Example(**scenario_data)
    else:
        scenario = Scenario(**scenario_data)
    controller = argparse.Namespace(
        first_dispatch=record["first_dispatch"],
        reception=(record["change"] or {}).get("tick"),
    )
    selected = {}
    change = None
    messages = [case["instruction"]]
    events = record["events"]
    feedback = ""
    active = None
    with World(scenario.layout) as world:
        if dynamic:
            fixture = Friction(world, scenario)
        for f in record["ticks"]:
            tick = f["tick"]
            if dynamic and tick <= 12:
                preface(scenario, world)
            delta = None if dynamic else stimulus(scenario, world, controller, change)
            if delta:
                assert delta["tick"] == record["change"]["tick"]
                change = delta
                if delta["message"]:
                    messages.append(delta["message"])
            np.testing.assert_allclose(world.read(), f["actual"], rtol=0, atol=1e-7)
            np.testing.assert_allclose(world.truth(), f["poses"], rtol=0, atol=1e-7)
            image = world.view()
            hasher = sha256()
            for buf in image:
                hasher.update(buf.tobytes())
            if hasher.hexdigest() != f["frame"]:
                raise ValueError(f"Render drift at {case['name']} tick {tick}")
            if (
                any(
                    im["tick"] == tick for q in record["requests"] for im in q["images"]
                )
                or (
                    dynamic
                    and any(
                        q["images"][0]["tick"] <= tick <= q["images"][-1]["tick"]
                        for q in record["requests"]
                    )
                )
                or f["phase"] == "hold"
                and tick == events[-1]["tick"]
            ):
                selected[tick] = measure(tick, f["captured"], image)
            for e in [x for x in events if x["tick"] == tick]:
                if e["kind"] == "interrupt":
                    feedback = e["message"]
                if e["kind"] == "submit":
                    q = record["requests"][e["number"]]
                    query = Input(
                        e["epoch"],
                        tuple(messages),
                        selected.get(
                            0
                            if config.get("anchor") and len(messages) > 1
                            else tick - 12
                        ),
                        selected[tick],
                        feedback,
                        holding=q.get("holding", False),
                    )
                    if "check_roles" in config:
                        sys.path.insert(0, str(ROOT / "scripts/rua_dynamics"))
                        from rua_revision.guard import conflict as revision_conflict

                        recorded = {
                            key: item.record()
                            for key, item in query.current.regions.items()
                        }
                        assert e["regions"] == json.loads(json.dumps(recorded))
                        reason = revision_conflict(query, q["pair"])
                        for action in events:
                            if action.get("request") != e["number"]:
                                continue
                            if action["kind"] == "appearance_veto":
                                assert config["check_roles"] and reason
                                assert all(action[k] == reason[k] for k in reason)
                            if (
                                action["kind"] in ("dispatch", "resume")
                                and config["check_roles"]
                            ):
                                assert reason is None
                    if dynamic:
                        from appearance import conflict

                        veto = next(
                            (
                                x
                                for x in events
                                if x["kind"] == "appearance_veto"
                                and x["request"] == e["number"]
                            ),
                            None,
                        )
                        if config["guard"] and q["pair"] and q["pair"] != "XX":
                            measured = conflict(query, q["pair"])
                            if veto:
                                assert measured and all(
                                    measured[k] == veto[k] for k in measured
                                )
                            if any(
                                x["kind"] == "dispatch" and x["request"] == e["number"]
                                for x in events
                            ):
                                assert measured is None
                        window = tuple(selected[n] for n in range(tick - 12, tick + 1))
                        payload, pictures, notes = packet(
                            query, window, config["profile"], config["mode"]
                        )
                    else:
                        payload, pictures, notes = request(
                            query,
                            q.get("profile", config["profile"])
                            if "routing" in config
                            else config["profile"],
                            config["memory"],
                            config["syntax"],
                        )
                    body = json.dumps(
                        payload, separators=(",", ":"), ensure_ascii=False
                    ).encode()
                    assert pictures == q["images"] and notes == q["notes"]
                    assert sha256(body).hexdigest() == q["request_sha256"]
                if e["kind"] == "dispatch":
                    active = selected[e["query_tick"]], *e["pair"]
                if e["kind"] == "resume":
                    before, pick, _ = active
                    active = (
                        before,
                        pick,
                        selected[e["query_tick"]].regions[e["pair"][1]],
                    )
                if e["kind"] == "wrist":
                    before, pick, _ = active
                    check = wrist_check(before.regions[pick], world.view("wrist"))
                    assert all(e[k] == v for k, v in check.items())
                if e["kind"] == "finish" and e["status"] in ("verified", "unconfirmed"):
                    before, pick, tray = active
                    assert reached(before, selected[tick], pick, tray) == (
                        e["status"] == "verified"
                    )
            if dynamic:
                fixture.before_step(tick, f["phase"])
            world.step(f["command"])
        if dynamic:
            assert fixture.log == record["fixture"]
    assert bool(change) == bool(record["change"])


def raw_group(root, name):
    d = root / name
    manifest = read(d / "manifest.json")
    return manifest, [
        read(d / f"{i:03}" / "record.json") for i in range(len(manifest["cases"]))
    ]


def check_restart(records, runs):
    previous_count = 0
    for restart in runs:
        n = len(restart["previous"])
        assert previous_count <= n < len(records)
        if n == previous_count:
            assert "partial" in restart
        assert restart["missing"] == list(range(n, len(records)))
        assert restart["when"].endswith("+00:00")
        for i, record in enumerate(records[:n]):
            line = json.dumps(
                record, separators=(",", ":"), allow_nan=False, ensure_ascii=False
            )
            assert sha256((line + "\n").encode()).hexdigest() == restart["previous"][i]
        previous_count = n


def pack(root, report, study):
    path = report / ARCHIVE
    with lzma.open(path, "xt", encoding="utf8", preset=5) as output:
        for name in study["batches"]:
            if not re.fullmatch("[a-z0-9-]+", name):
                raise ValueError("Unexpected batch name")
            m, rs = raw_group(root, name)
            restarts = load_restarts(root / name)
            assert study.get("restarts", {}).get(name, []) == restarts
            for rel, key in m["version"]["sources"].items():
                f = (
                    root / (name + "-src") / Path(rel).name
                    if rel.startswith(
                        (
                            "scripts/rua_stream/",
                            "scripts/rua_dynamics/",
                            "scripts/rua_switch/",
                            "scripts/rua_revision/",
                        )
                    )
                    else ROOT / rel
                )
                assert fingerprint(f) == key
            line = json.dumps(
                [name, m, rs],
                ensure_ascii=False,
                separators=(",", ":"),
                allow_nan=False,
            )
            if "/home/" in line or "/dev/shm/" in line:
                raise ValueError("Only publish synthetic control traces")
            output.write(line + "\n")
    path.with_suffix(".xz.sha256").write_text(
        f"{fingerprint(path)}  {ARCHIVE}\n", encoding="ascii"
    )


def review(report, study, simulate=(), current=True):
    from rua_transfer.serve_models import spec

    path = report / ARCHIVE
    if fingerprint(path) != path.with_suffix(".xz.sha256").read_text().split()[0]:
        raise ValueError("Archive checksum mismatch")
    result = {}
    manifests = {}
    initial_views = {}
    registered = study.get("registered", {})
    panels = {}
    covered = set()
    for split, key in study.get("protocols", {}).items():
        assert split in ("new", "shift")
        protocol = read(report / f"protocol-{split}.json")
        assert digest(protocol) == key
        panels[split] = protocol.get("arms", protocol.get("groups"))
        assert isinstance(panels[split], dict) and panels[split]
    if study.get("protocol_sha256"):
        protocol = read(report / "protocol.json")
        assert digest(protocol) == study["protocol_sha256"]
        assert (
            protocol["schema"] == "rua-stream-3" and len(protocol["registered"]) == 24
        )
        assert sum(v["n"] for v in protocol["registered"].values()) == 512
        registered = protocol["registered"]
    with lzma.open(path, "rt", encoding="utf8") as inp:
        for expected in study["batches"]:
            line = inp.readline(64 << 20)
            assert line.endswith("\n")
            name, m, rs = json.loads(line)
            assert name == expected and name not in result
            check_restart(rs, study.get("restarts", {}).get(name, []))
            manifests[name] = m
            v = m["version"]
            cfg = v["config"]
            if "release" in cfg:
                from rua_revision import checkpoint

                assert cfg["profile"] == checkpoint.profile(cfg["release"])
                assert v["server"] == checkpoint.spec(cfg["release"])
            else:
                assert v["server"] == spec(cfg["profile"])
            if "routing" in v["config"]:
                assert v["both"] == {p: spec(p) for p in ("4b", "27b")}
            if current and name in study["candidates"]:
                for rel, key in v["sources"].items():
                    assert not Path(rel).is_absolute() and ".." not in Path(rel).parts
                    if fingerprint(ROOT / rel) != key:
                        raise ValueError("Source drift: " + rel)
            if name in study.get("panels", {}):
                lock = study["panels"][name]
                assert digest(m) == lock["digest"] and len(rs) == lock["n"]
                if panels:
                    cfg = v["config"]
                    arm = (
                        cfg["routing"]
                        if "routing" in cfg
                        else cfg.get("release", cfg["profile"]) + "-" + v["arm"]
                    )
                    assert panels[m["split"]][arm] == lock
                    assert (m["split"], arm) not in covered
                    covered.add((m["split"], arm))
            if name in registered:
                lock = registered[name]
                assert m["split"] == lock["split"] and m["seed"] == lock["seed"]
                assert len(rs) == lock["n"] and v["config"] == lock["config"]
                assert v["preface"] == "synchronized" and v["held_tool"]
            a = result[name] = audit_batch(m, rs)
            initial_views[name] = {
                c["name"]: r["requests"][0]["images"]
                for c, r in zip(m["cases"], rs, strict=True)
            }
            print(
                name,
                a["overall"]["passed"],
                "/",
                a["overall"]["n"],
                "wrong",
                a["overall"]["wrong_motion"],
                "false",
                a["overall"]["false_confirmation"],
                "overruns",
                a["overall"]["overruns"],
                flush=True,
            )
            if name in simulate:
                for case, r in zip(m["cases"], rs, strict=True):
                    replay(case, r, v["config"])
                print("  re-rendered", a["overall"]["tick_count"], "ticks", flush=True)
        assert not inp.read(1)
    assert covered == {(split, arm) for split, arms in panels.items() for arm in arms}
    assert set(study.get("panels", {})) <= set(manifests)
    assert set(study.get("restarts", {})) <= set(manifests)
    for dev, test in study.get("frozen", []):
        assert manifests[dev]["version"] == manifests[test]["version"]
    for test, lock in registered.items():
        if "development" in lock:
            assert (
                manifests[lock["development"]]["version"] == manifests[test]["version"]
            )
        assert digest(manifests[test]["cases"]) == lock["cases"]
        assert digest(manifests[test]["version"]) == lock["version"]
    for keys in study.get("comparisons", []):
        first = manifests[keys[0]]
        for name in keys[1:]:
            other = manifests[name]
            assert first["version"]["sources"] == other["version"]["sources"]
            reference = [
                c
                for c in first["cases"]
                if c["family"] in {t["family"] for t in other["cases"]}
            ]
            assert reference == other["cases"]
            for key, images in initial_views[name].items():
                # Match every shared exposure, including labelled model pixels.
                base = initial_views[keys[0]][key]
                if "mode" in first["version"]["config"]:
                    assert base[0] == images[0] and base[-1] == images[-1]
                else:
                    assert base[-len(images) :] == images
    return dict(study_sha256=digest(study), batches=result)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--pack-root", type=Path)
    ap.add_argument("--records-only", action="store_true")
    ap.add_argument("--simulate", nargs="+", default=[])
    a = ap.parse_args()
    study = read(a.report / "study.json")
    if set(a.simulate) - set(study["batches"]):
        ap.error("Unknown replay batch")
    if a.pack_root:
        pack(a.pack_root, a.report, study)
    actual = review(a.report, study, a.simulate, not a.records_only)
    target = a.report / "summary.json"
    if a.pack_root:
        with target.open("x", encoding="utf8") as f:
            json.dump(actual, f, ensure_ascii=False, allow_nan=False, indent=2)
            f.write("\n")
    if actual != read(target):
        raise ValueError("Scores differ from recorded simulation")
    print("Verified recorded observations and commands. No model or robot connected.")


if __name__ == "__main__":
    main()
