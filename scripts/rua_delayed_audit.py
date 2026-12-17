"""Audit recorded commands whose target selection can follow active observation.

The original single-frame audit is pinned in the language experiments. Keep
that verifier byte-for-byte stable and check later decisions separately here.
"""

import re
from verify_rua_dojo import CAMERAS, channels
from verify_rua_stream import ms


def validate_motion(rows):
    assert rows and rows[0]["saved"]
    prev = 0
    events = []
    for i, r in enumerate(rows):
        assert r["tick"] == i and prev <= r["started"] <= r["decided"] <= r["done"]
        prev = r["done"]
        assert r["instruction"] == rows[0]["instruction"] and r["instruction"].strip()
        assert r["images"].keys() == CAMERAS
        assert all(re.fullmatch(r"[a-f0-9]{64}", v) for v in r["images"].values())
        channels(r["state"], observed=True)
        if r["action"] is not None:
            assert r["terminal"] is None
            channels(r["action"], observed=False)
            delta = []
            for side in ("left", "right"):
                key = side + "_arm_joint_state"
                delta.append(
                    max(
                        abs(q - p)
                        for q, p in zip(r["action"][key], r["state"][key], strict=True)
                    )
                )
            assert min(delta) < 1e-7 and max(delta) <= 0.1250001
        else:
            assert i == len(rows) - 1 and r["terminal"] in ("finished", "stopped")
        if r["events"] or r["terminal"] or i == 0 or rows[i - 1]["phase"] != r["phase"]:
            assert r["saved"]
        for e in r["events"]:
            assert e["tick"] == i
            events.append(e)
    return events


def check_episode(
    rows, *, decision_tick, finishes=("finish_hold", "finish_stack"), decision_limit=14
):
    events = validate_motion(rows)
    replies = []
    for index, event in enumerate(events):
        label = event["event"]
        if label not in ("decision", "review"):
            continue
        tick = event["tick"]
        row = rows[tick]
        assert tick == decision_tick and tick > 0 and row["saved"]
        q = event["response"]
        if label == "decision":
            assert not replies
        else:
            assert len(replies) == 1 and events[index - 1]["event"] == "conflict"
            assert q["sent"] >= replies[0]["end"]
            assert q["image_sha256"] == replies[0]["image_sha256"]
            assert q["request_sha256"] != replies[0]["request_sha256"]
        assert row["started"] <= q["sent"] <= q["first"] <= q["end"] <= row["decided"]
        assert 0 < q["output_tokens"] <= decision_limit and q["input_tokens"] > 0
        assert all(
            re.fullmatch(r"[0-9a-f]{64}", q[key])
            for key in ("image_sha256", "request_sha256")
        )
        replies.append(q)
    end = rows[-1]
    reasons = [e["reason"] for e in events if e["event"] == "reason"]
    if end["terminal"] == "finished":
        assert replies and events[-1]["event"] in finishes
    if end["terminal"] == "stopped":
        assert reasons
    return dict(
        steps=sum(r["action"] is not None for r in rows),
        terminal=end["terminal"] or "environment_end",
        reason=reasons[-1] if reasons else None,
        instructions=[rows[0]["instruction"]],
        proposal=replies[0]["text"] if replies else None,
        revision=replies[1]["text"] if len(replies) == 2 else None,
        model_calls=len(replies),
        elapsed_ms=ms(end["done"] - rows[0]["started"]),
        lifts=sum(
            e.get("elevated", False) and e.get("seen", False)
            for e in events
            if e["event"] == "lift"
        ),
    )
