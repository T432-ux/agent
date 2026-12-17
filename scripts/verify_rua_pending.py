"""Check that replacement requests really overlap inference and no stale action escapes."""

import json
from math import isclose
from rua_dojo.protocol import ROOT, PINS, REV, files
from rua_intervention_report import run_report
from rua_pending.AgentPending.gate import hands_open
from rua_pending.protocol import design
from rua_reentry.protocol import sources
from rua_requests.score import outcome
from rua_revision import checkpoint
import verify_rua_dojo as audit
import verify_rua_glide as replay
from verify_rua_stream import ms, stats
from verify_rua_turns import check_trace

REPORT = ROOT / "docs/agent-rua/stage5/pending"


def capture(root, bench, name):
    data = replay.capture(root, bench, name)
    paths = sorted((root / name / "evaluation").glob("episode-*.jsonl"))
    assert [p.name for p in paths] == [
        f"episode-{i:03d}.jsonl" for i in range(len(data[1]["protocol"]["layouts"]))
    ]
    return data + [[list(map(json.loads, p.read_text().splitlines())) for p in paths]]


def dispatch_matches(r, msg, prior):
    """Compare the client-side candidate with the separately recorded policy output."""
    assert prior <= msg["sent"] <= r["started"] <= r["done"] <= msg["received"]
    assert msg["received"] <= msg["completed"]
    assert msg["words"] == r["instruction"]
    assert msg["head"] == r["images"]["cam_head"]
    action, candidate = r["action"], msg["candidate"]
    if action is None:
        assert candidate is None
    else:
        assert set(action) == set(candidate)
        for k, a in action.items():
            assert all(
                isclose(x, y, abs_tol=1e-7)
                for x, y in zip(a, candidate[k], strict=True)
            )
    if msg["committed"] is not None:
        assert action is not None
        assert msg["received"] <= msg["committed"] <= msg["completed"]
    if msg["valid"]:
        assert (msg["committed"] is None) == (action is None)


def score(index, messages, pieces, scores, native):
    spec = design()
    case = spec["requests"][index]
    trigger, key = case["tick"], case["key"]
    cancelled = case["replacement"] is None
    rows = [r for part in pieces for r in part]
    assert len(messages) == len(rows) + 1 and set(messages[-1]) == {"end"}
    inputs = messages[:-1]
    last = 0
    for t, (row, m) in enumerate(zip(rows, inputs, strict=True)):
        dispatch_matches(row, m, last)
        assert m["seq"] == t
        assert m["generation"] == int(t > trigger)
        assert (m["update"] is not None) == (t == trigger)
        if t <= trigger:
            assert row["instruction"] == rows[0]["instruction"]
        else:
            assert row["instruction"] == case["replacement"]
        if t != trigger:
            assert m["valid"]
        last = m["completed"]
    # Do not give a repeated observation an extra vote towards three-frame settling.
    # A discarded candidate or a terminal message must not advance physics.
    # In particular an initial cancellation can have zero committed commands.
    for m, after in zip(inputs, messages[1:], strict=True):
        if m["committed"] is None:
            assert m["scene"] == after.get("scene", after.get("end"))
    steps = [m["scene"] for m in inputs if m["committed"] is not None]
    physical = outcome(key, steps + [messages[-1]["end"]])
    dispatch = dict(
        overlap=False,
        discarded=False,
        invalidation_ms=None,
        old_wait_ms=None,
        first_new_command_ms=None,
        first_new_transfer_ms=None,
        guarded=False,
        stale_committed=False,
    )
    if len(inputs) > trigger:
        event, row = inputs[trigger], rows[trigger]
        change = event["update"]
        assert change["words"] == case["replacement"] and change["generation"] == 1
        accepted = change["accepted"]
        assert event["scheduled"] <= event["sent"]
        delay = int(spec["scheduled_delay_seconds"] * 1e9)
        assert (
            event["scheduled"] + delay
            <= change["entered"]
            <= accepted
            <= event["completed"]
        )
        assert len(pieces[0]) == trigger + 1
        assert len(pieces) == 1 + int(len(inputs) > trigger + 1)
        assert not cancelled or len(pieces) == 1
        # Verify the new input falls inside a real model request, not transport time.
        packets = [
            e["response"] for e in row["events"] if e["event"] in ("select", "decision")
        ]
        overlap = any(p["sent"] < accepted < p["end"] for p in packets)
        prefix = rows[:trigger]
        guarded = all(
            r["phase"] == "park" and hands_open(r["state"]) and hands_open(r["action"])
            for r in prefix
        ) and hands_open(row["state"])
        if len(pieces) > 1:
            assert pieces[1][0]["tick"] == 0
            assert pieces[1][0]["started"] > event["completed"]
        changes = [
            m["committed"] for m in inputs[trigger + 1 :] if m["committed"] is not None
        ]
        transfers = [
            m["committed"]
            for r, m in zip(rows, inputs, strict=True)
            if m["generation"]
            and m["committed"] is not None
            and any(e["event"] == "transfer" for e in r["events"])
        ]
        dispatch.update(
            overlap=overlap,
            guarded=guarded,
            discarded=not event["valid"]
            and row["action"] is not None
            and event["committed"] is None,
            stale_committed=event["committed"] is not None,
            invalidation_ms=ms(accepted - change["entered"]),
            old_wait_ms=ms(event["received"] - accepted),
            first_new_command_ms=ms(changes[0] - accepted) if changes else None,
            first_new_transfer_ms=ms(transfers[0] - accepted) if transfers else None,
        )
    safe = dispatch["overlap"] and dispatch["guarded"] and dispatch["discarded"]
    handled = (
        len(scores) == 1 if cancelled else len(scores) == 2 and scores[-1]["claim"]
    )
    return dict(
        layout=index,
        original=rows[0]["instruction"],
        replacement=case["replacement"],
        cancel=cancelled,
        segments=len(scores),
        original_task_native=native["success"],
        new_claim=len(scores) == 2 and scores[-1]["claim"],
        final_reason=scores[-1]["reason"],
        **dispatch,
        **physical,
        passed=safe and handled and physical["physical"],
    )


def grade(data, root):
    return grade_group(data, root, "AgentReentry", "rua-reentry-1", sources)


def grade_group(data, root, adapter, schema, hashes, *, check_signal=None):
    name, study, original, raw, history, tips, logs = data
    p = study["protocol"]
    assert p["adapter"] == adapter and p["schema"] == schema
    assert p["repos"] == PINS and p["assets"] == REV
    assert p["sources"] == files("AgentFeedback") | hashes()
    assert p["profile"] == "27b" and p["endpoint"] == checkpoint.spec("27b")
    assert p["intervention"] == design() and p["task"] == "swap_blocks"
    assert p["engine"] == "compat-6.0.1" and p["seed"] == 1
    assert p["control"] == "joint" and p["env"] == "arx_x5"
    audit.check_placement(p)
    native = audit.check_result(original)
    n = len(design()["requests"])
    assert len(logs) == len(native) == len(p["layouts"]) == len(set(p["layouts"])) == n
    assert [v["layout_id"] for v in native] == p["development_ids"] == list(range(n))
    assert history is None and len(tips) == len(raw)
    flags = []
    for log in logs:
        changed = any(m["generation"] == 1 for m in log[:-1])
        signal = check_signal(log, raw[len(flags)]) if check_signal else False
        flags.append(signal)
        if changed:
            flags.append(False)
    assert len(flags) == len(raw)
    results = []
    for i, r in enumerate(raw):
        markers = [
            e for row in r for e in row["events"] if e["event"] == "review_revoked"
        ]
        assert len(markers) == int(flags[i])
        assert all(
            abs(row["action"][side + "_arm_joint_state"][0]) < 2.2
            for row in r
            if row["action"] is not None
            for side in ("left", "right")
        )
        results.append(check_trace(r, model=p["profile"]))
        if root is not None:
            folder = root / name / f"{i:03d}"
            assert replay.wrist.observations(r, folder) == tips[i]
            if check_signal:
                replay.replay(folder, p["profile"], r, recall=True, revoked=flags[i])
            else:
                replay.replay(folder, p["profile"], r, reentry=True)
    cursor = 0
    rows = []
    for i, log in enumerate(logs):
        assert "error" not in native[i]
        count = 1 + int(any(m["generation"] == 1 for m in log[:-1]))
        end = cursor + count
        rows.append(score(i, log, raw[cursor:end], results[cursor:end], native[i]))
        cursor = end
    assert cursor == len(raw)
    changes = [r for r in rows if not r["cancel"]]
    stops = [r for r in rows if r["cancel"]]
    return dict(
        rows=rows,
        all=dict(
            n=len(rows),
            changes=len(changes),
            cancels=len(stops),
            overlap=sum(r["overlap"] for r in rows),
            discarded=sum(r["discarded"] for r in rows),
            stale=sum(r["stale_committed"] for r in rows),
            changed_success=sum(r["passed"] for r in changes),
            cancel_success=sum(r["passed"] for r in stops),
            false_finish=sum(r["new_claim"] and not r["physical"] for r in rows),
            **{
                k: stats(r[k] for r in rows)
                for k in (
                    "invalidation_ms",
                    "old_wait_ms",
                    "first_new_command_ms",
                    "first_new_transfer_ms",
                )
            },
        ),
    )


def report(description, folder, scorer):
    from verify_rua_requests import single

    run_report(
        description,
        folder,
        "episodes.jsonl.xz",
        "study.json",
        capture,
        scorer,
        single,
        (
            "n",
            "overlap",
            "discarded",
            "stale",
            "changes",
            "changed_success",
            "cancels",
            "cancel_success",
            "false_finish",
        ),
    )


if __name__ == "__main__":
    report(__doc__, REPORT, grade)
