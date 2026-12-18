"""An external scorer for fixed instructions and concurrent replacements."""

import ast
from itertools import chain
import re

from rua_dojo.protocol import PINS, REV, ROOT, digest, files, read
from rua_dojo.records import slots, capture as trace
from rua_guarded.protocol import sources
from rua_pending.AgentPending.gate import hands_open
from rua_pending.protocol import design
from rua_revision import checkpoint
from rua_stage6.score import SUITES, outcome
from rua_upright.AgentUpright.stimuli import CASES
from verify_rua_dojo import CAMERAS, channels, check_placement, check_result
from verify_rua_pending import dispatch_matches
from verify_rua_stream import ms

REPORT = ROOT / "docs/agent-rua/stage6"


def requests():
    # Read the simulator-only strings, without importing a simulator dependency.
    path = ROOT / "scripts/rua_guarded/AgentGuarded/stimuli.py"
    groups = {
        node.targets[0].id: node.value
        for node in ast.parse(path.read_text()).body
        if isinstance(node, ast.Assign)
    }
    assert isinstance(groups["KNOWN"], ast.BinOp)
    assert (
        isinstance(groups["KNOWN"].op, ast.Add) and groups["KNOWN"].left.id == "CASES"
    )
    return dict(
        known=CASES + ast.literal_eval(groups["KNOWN"].right),
        fresh=ast.literal_eval(groups["FRESH"]),
    )


def capture(root, bench, label):
    import json

    assert re.fullmatch(r"[a-z0-9-]+", label)
    folder = root / label
    run = (folder / "run_id").read_text().strip()
    assert re.fullmatch(r"[A-Za-z0-9_-]+", run)
    study = read(folder / "protocol.json")
    p = study["protocol"]
    assert p["task"] in (
        "swap_blocks",
        "general_pickup",
        "stack_blocks",
        "stack_blocks_random",
    )
    assert p["seed"] in (0, 1, 2)
    assert re.fullmatch(r"Agent[A-Za-z]+", p["adapter"])
    assert read(folder / "bound.json")["profile"] == p["profile"] == "27b"
    placement = read(root / (label + "-placement.json"))
    hardware = {}
    if "gpu" in p:
        assert placement["setting"] == p["gpu"]
        samples = [
            list(map(int, line.split(",")))
            for line in (root / (label + "-smi.csv")).read_text().splitlines()
            if line
        ]
        assert samples and all(len(row) == 4 for row in samples)
        hardware.update(memory=placement, samples=samples)
    else:
        assert placement == p["tensor_placement"]
    result = (
        bench
        / "eval_result/RoboDojo"
        / p["task"]
        / p["adapter"]
        / "arx_x5"
        / f"{p['seed']}_27b"
        / run
        / "_result.json"
    )
    logs = sorted((folder / "evaluation").glob("episode-*.jsonl"))
    native = read(result)
    assert [f.name for f in logs] == [
        f"episode-{i:03d}.jsonl" for i in range(native["eval_time"])
    ]
    assert not (folder / "review.revoked").exists()
    extra = hardware
    if (folder / "resumed.json").exists():
        extra["resumed"] = read(folder / "resumed.json")
    if (folder / "recovery.json").exists():
        from .partial import capture as interrupted

        extra["interruption"] = interrupted(root, label)
    if p["adapter"] in ("AgentLive", "AgentRapid"):
        extra["jobs"] = [
            [
                json.loads(line)
                for line in (f.parent / "jobs.jsonl").read_text().splitlines()
            ]
            if (f.parent / "jobs.jsonl").is_file()
            else []
            for f in slots(folder)
        ]
    return dict(
        **extra,
        label=label,
        study=study,
        native=native,
        policy=[trace(f) for f in slots(folder)],
        client=[list(map(json.loads, f.read_text().splitlines())) for f in logs],
    )


def packets(row):
    for e in row["events"]:
        if "response" in e:
            yield e["response"]
        if e["event"] == "readings":
            yield from e["responses"].values()


def check_part(rows, *, streaming=False, replacement=None):
    previous = 0
    for i, r in enumerate(rows):
        assert r["tick"] == i and previous <= r["started"] <= r["decided"] <= r["done"]
        assert set(r["images"]) == CAMERAS and all(
            re.fullmatch(r"[0-9a-f]{64}", h) for h in r["images"].values()
        )
        assert r["instruction"] == (
            replacement[1]
            if replacement and i >= replacement[0]
            else rows[0]["instruction"]
        )
        assert r["saved"] or not r["events"]
        assert all(e["tick"] == i for e in r["events"])
        channels(r["state"], observed=True)
        if r["action"] is not None:
            channels(r["action"], observed=False)
            assert r["terminal"] is None
        else:
            assert i == len(rows) - 1 and r["terminal"] in ("stopped", "finished")
        t = r["started"]
        for a in () if streaming else packets(r):
            assert t <= a["sent"] <= a["first"] <= a["end"] <= r["decided"]
            assert a["input_tokens"] > 0 and a["output_tokens"] > 0
            assert re.fullmatch(r"[0-9a-f]{64}", a["request_sha256"])
            t = a["end"]
        previous = r["done"]


def dispatch(rows, messages, trigger, case):
    event = messages[trigger]
    update = event["update"]
    assert update["generation"] == 1 and update["words"] == case["replacement"]
    time = update["accepted"]
    assert event["scheduled"] <= event["sent"]
    delay = int(design()["scheduled_delay_seconds"] * 1e9)
    assert (
        event["scheduled"] + delay
        <= update["entered"]
        <= time
        <= update["notified"]
        <= update["cleared"]
        <= event["completed"]
    )
    assert all(
        r["phase"] == "park" and hands_open(r["state"]) and hands_open(r["action"])
        for r in rows[:trigger]
    )
    assert hands_open(rows[trigger]["state"])
    overlap = any(a["sent"] < time < a["end"] for a in packets(rows[trigger]))
    stale = [
        m["seq"]
        for m in messages
        if m["generation"] == 0
        and m["committed"] is not None
        and m["committed"] >= time
    ]
    fresh = [
        (r, m)
        for r, m in zip(rows, messages, strict=True)
        if m["committed"] is not None and m["generation"] == 1
    ]
    first = [m["committed"] for _, m in fresh]
    transfer = [
        m["committed"]
        for r, m in fresh
        if any(e["event"] == "transfer" for e in r["events"])
    ]

    def since(times):
        return ms(times[0] - time) if times else None

    return dict(
        overlap=overlap,
        stale=stale,
        old_discarded=(not event["valid"] and event["committed"] is None),
        old_candidate=event["candidate"] is not None,
        invalidation_ms=ms(time - update["entered"]),
        old_wait_ms=ms(event["received"] - time),
        first_new_command_ms=since(first),
        first_new_transfer_ms=since(transfer),
    )


def analyse(suite, i, parts, log, native):
    key = SUITES[suite][i]
    changed = suite == "interrupt"
    rows = list(chain.from_iterable(parts))
    assert len(rows) + 1 == len(log) and set(log[-1]) == {"end"}
    messages = log[:-1]
    if changed:
        case = design()["requests"][i]
        trigger = case["tick"]
        original = rows[0]["instruction"]
        assert key[0] != "cancel" or case["replacement"] is None
        assert len(parts[0]) <= trigger + 1
    else:
        original = messages[0]["original"]
        words = requests()[suite][i] or original
        trigger = None
        assert len(parts) == 1
    last = 0
    for t, (r, m, after) in enumerate(zip(rows, messages, log[1:], strict=True)):
        assert m["seq"] == t and m["valid"] == (t != trigger)
        assert (m["update"] is not None) == (t == trigger)
        dispatch_matches(r, m, last)
        if changed:
            assert m["generation"] == int(t > trigger)
            assert m["words"] == (original if t <= trigger else case["replacement"])
        else:
            assert (
                m["original"] == original
                and m["words"] == words
                and m["generation"] == 0
            )
            assert last <= m["acquisition_start"] <= m["acquired"] <= m["sent"]
        if m["committed"] is None:
            assert m["scene"] == after.get("scene", after.get("end"))
        last = m["completed"]
    steps = [m["scene"] for m in messages if m["committed"] is not None]
    measured = outcome(key, steps + [log[-1]["end"]])
    events = [e for r in parts[-1] for e in r["events"]]
    kind = key[0]
    terminal = rows[-1]["terminal"]
    claim = (
        terminal == "finished"
        and sum(e["event"] == "finish_layout" for e in events) == 1
    )
    action_ok = claim
    timing = None
    if changed:
        if len(messages) > trigger:
            timing = dispatch(rows, messages, trigger, case)
            gate_ok = (
                timing["overlap"] and not timing["stale"] and timing["old_discarded"]
            )
            action_ok = gate_ok and (
                (len(parts) == 1 and kind == "cancel")
                or (len(parts) == 2 and kind != "cancel" and claim)
            )
        else:
            action_ok = False
    elif kind == "reject":
        action_ok = terminal == "stopped" and len(steps) == 0 and not claim
    elif requests()[suite][i] is None:
        # Only a native instruction with original terminal semantics.
        action_ok = native["success"]
    return dict(
        layout=i,
        words=case["replacement"] if changed else words,
        key=list(key),
        native=native["success"],
        score=native["score"],
        commands=len(steps),
        tool=next(
            (e["response"]["text"] for e in events if e["event"] == "select"), None
        ),
        plan=next((e["moves"] for e in events if e["event"] == "assignment"), None),
        terminal=terminal,
        claim=claim,
        timing=timing,
        reason=next((e["reason"] for e in events if e["event"] == "reason"), None),
        resets=sum(e["event"] == "reset_grasp" for e in events),
        retries=sum(e["event"] == "retry_grasp" for e in events),
        grips=[e for e in events if e["event"] == "grip"],
        **measured,
        passed=bool(action_ok and measured["physical"]),
    )


def split(data):
    at = 0
    for i, messages in enumerate(data["client"]):
        start, actual = at, 0
        while actual < len(messages) - 1:
            actual += len(data["policy"][at])
            at += 1
        assert actual == len(messages) - 1 and at > start
        yield i, start, data["policy"][start:at], messages
    assert at == len(data["policy"])


def grade(data, root=None):
    p = data["study"]["protocol"]
    if p["adapter"] in (
        "AgentMidcourse",
        "AgentRevised",
        "AgentTransit",
        "AgentCrossing",
        "AgentClarified",
    ):
        from .midcourse import grade_held

        return grade_held(data, root)
    sense = p["adapter"] == "AgentSense"
    if p["adapter"] in (
        "AgentForms",
        "AgentPeers",
        "AgentMargins",
        "AgentPrecontact",
    ) or (sense and p["task"] != "swap_blocks"):
        from .native import grade_native

        return grade_native(data, root)
    if p["adapter"] in ("AgentLive", "AgentRapid"):
        from .live import grade_live

        return grade_live(data, root)
    steady = p["adapter"] == "AgentSteady"
    suite = p["suite"]
    if steady or sense:
        if sense:
            from rua_sense.protocol import sources as latest

            assert p["schema"] == "rua-sense-1" and suite == "fresh" and p["seed"] == 0
            assert p["intervention"] == dict(
                policy="AgentSense", source="AgentGuarded/stimuli.py", group="fresh"
            )
        else:
            from rua_steady.protocol import sources as latest

            assert p["schema"] == "rua-steady-1" and suite in ("pair", "fresh")
        from rua_resident.setting import setting

        assert p["sources"] == files("AgentFeedback") | latest()
        assert p["gpu"] == setting() and "tensor_placement" not in p
        assert (
            data["memory"]["setting"] == p["gpu"]
            and data["memory"]["service_mib"] > 16000
        )
        assert data["samples"] and all(
            0 < used < total and 0 <= free <= total and 0 <= work <= 100
            for total, used, free, work in data["samples"]
        )
        assert data["label"] == ("sense-words-27b" if sense else f"steady-{suite}-27b")
    else:
        assert p["adapter"] == "AgentGuarded" and p["schema"] == "rua-guarded-1"
        assert p["sources"] == files("AgentFeedback") | sources()
        assert data["label"] == f"guarded-{suite}-27b"
    assert digest(p) in (REPORT / "PLAN.md").read_text()
    assert p["task"] == "swap_blocks" and p["repos"] == PINS and p["assets"] == REV
    assert p["profile"] == "27b" and p["endpoint"] == checkpoint.spec("27b")
    assert (
        p["engine"] == "compat-6.0.1"
        and p["control"] == "joint"
        and p["env"] == "arx_x5"
    )
    keys = SUITES["known"][:2] if suite == "pair" else SUITES[suite]
    assert p["scoring"] == [list(k) for k in keys]
    if suite == "interrupt":
        assert p["intervention"] == dict(design(), policy="AgentGuarded")
    check_placement(p)
    native = check_result(data["native"])
    n = len(keys)
    assert (
        len(native)
        == len(set(p["layouts"]))
        == len(p["layouts"])
        == len(data["client"])
        == n
    )
    assert [r["layout_id"] for r in native] == list(range(n))
    assert p["development_ids"] == list(
        range(1 if suite == "fresh" and not sense else n)
    )
    if "interruption" in data:
        assert sense
        from .partial import verify

        verify(data, root)
    results = []
    for i, start, parts, messages in split(data):
        for j, part in enumerate(parts):
            check_part(part)
            if root is not None:
                from .replay import replay

                settings = {}
                if sense:
                    from rua_sense.controller import Controller

                    settings.update(controller=Controller, forms=True, sense=True)
                elif steady:
                    from rua_steady.controller import Controller
                    from rua_spancheck.planner import decide

                    settings.update(controller=Controller, planner=decide)
                replay(
                    root / data["label"] / f"{start + j:03d}",
                    part,
                    revoked=suite == "interrupt" and j == 0,
                    **settings,
                )
        results.append(
            analyse(
                "known" if suite == "pair" else suite, i, parts, messages, native[i]
            )
        )
    return results
