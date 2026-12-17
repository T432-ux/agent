"""Verify language interventions against independent object and switch trajectories."""

from functools import partial
import json
from rua_dojo.protocol import ROOT
from rua_intervention_report import run_report
from rua_requests.AgentRequests.stimuli import CASES, CANCEL, speak
from rua_requests.protocol import design, sources
from rua_requests.score import KEY, outcome
from verify_rua_compose import check_trace
from verify_rua_panel import grade_menu, sliding
from verify_rua_stream import ms
from verify_rua_dojo import channels

REPORT = ROOT / "docs/agent-rua/stage5/requests"


def capture(root, bench, name):
    data = sliding.capture(root, bench, name)
    folder = root / name / "evaluation"
    paths = sorted(folder.glob("episode-*.jsonl"))
    assert [f.name for f in paths] == [
        f"episode-{i:03d}.jsonl" for i in range(len(data[3]))
    ]
    return data + [
        [[json.loads(line) for line in p.read_text().splitlines()] for p in paths]
    ]


def policy(rows, *, model, trace=check_trace):
    if all(r["instruction"] == rows[0]["instruction"] for r in rows):
        return trace(rows, model=model)
    final = rows[-1]
    assert len(rows) == 7 and final["tick"] == 6
    assert rows[0]["instruction"] == CASES[9] and final["instruction"] == CANCEL
    assert final["terminal"] == "stopped" and final["saved"] and final["action"] is None
    assert final["events"] == [
        dict(event="reason", reason="Instruction changed", tick=6)
    ]
    assert rows[-2]["done"] <= final["started"] <= final["decided"] <= final["done"]
    assert rows[-2]["action"] is not None and not rows[-2]["terminal"]
    channels(final["state"], observed=True)
    result = trace(rows[:-1], model=model)
    result.update(
        status="stopped",
        reason="Instruction changed",
        claim=False,
        elapsed_ms=ms(final["done"] - rows[0]["started"]),
    )
    return result


def inspect_user(i, rows, log, result, *, utterance=speak, score_key=None):
    key = i if score_key is None else score_key
    assert len(log) == len(rows) + 1 and set(log[-1]) == {"end"}
    states = []
    for t, (message, row) in enumerate(zip(log[:-1], rows, strict=True)):
        assert message["tick"] == row["tick"] == t
        assert message["original"] == log[0]["original"]
        assert message["words"] == row["instruction"] == utterance(i, t)
        assert message["head"] == row["images"]["cam_head"]
        assert message["sent"] <= row["started"] <= row["done"] <= message["received"]
        states.append(message["scene"])
    states.append(log[-1]["end"])
    physical = outcome(key, states)
    kind, mode = KEY[key]
    cancel_ms = None
    if kind == "cancel":
        handled = result["reason"] == "Instruction changed" and len(rows) == 7
        if handled:
            cancel_ms = ms(rows[-1]["decided"] - log[-2]["sent"])
    elif kind == "decline":
        handled = result["status"] == "stopped" and result["steps"] == 0
    else:
        handled = result["claim"]
    return dict(
        index=i,
        instruction=utterance(i, 0),
        kind=kind,
        confirmation=mode,
        original_task_native=result["native"],
        selection=result["selection"],
        claim=result["claim"],
        reason=result["reason"],
        detail=result["detail"],
        steps=result["steps"],
        elapsed_ms=result["elapsed_ms"],
        cancel_ms=cancel_ms,
        first_changed_command_ms=result["first_changed_command_ms"],
        **physical,
        passed=handled and physical["physical"],
    )


def grade(data, root):
    return grade_user(
        data,
        root,
        "AgentRequests",
        "rua-requests-1",
        sources,
        check_trace,
        "compose",
        "AgentCompose",
    )


def grade_user(
    data,
    root,
    adapter,
    schema,
    hashes,
    trace,
    mode,
    policy_name,
    *,
    register=design,
    utterance=speak,
    keys=None,
):
    p = data[1]["protocol"]
    expected = dict(register(len(data[3])), policy=policy_name)
    assert p["task"] == "swap_blocks" and p["intervention"] == expected
    assert p["development_ids"] == list(range(len(data[3])))
    keys = tuple(range(len(data[3]))) if keys is None else keys
    assert len(keys) == len(data[3]) == len(data[6])
    assert expected["requests"] == [utterance(i, 0) for i in range(len(keys))]
    assert expected["scoring"] == [list(KEY[k]) for k in keys]
    base = grade_menu(
        data[:6],
        root,
        adapter,
        schema,
        hashes,
        partial(policy, model=p["profile"], trace=trace),
        mode,
    )
    rows = [
        inspect_user(i, raw, log, result, utterance=utterance, score_key=keys[i])
        for i, (raw, log, result) in enumerate(
            zip(data[3], data[6], base["rows"], strict=True)
        )
    ]
    execution = [r for r in rows if r["kind"] not in ("cancel", "decline")]
    guards = [r for r in rows if r["kind"] in ("cancel", "decline")]
    return dict(
        rows=rows,
        all=dict(
            n=len(rows),
            tasks=len(execution),
            physical=sum(r["physical"] for r in execution),
            completed=sum(r["passed"] for r in execution),
            guards=len(guards),
            respected=sum(r["passed"] for r in guards),
            false_finish=sum(r["claim"] and not r["physical"] for r in rows),
            presses=sum(len(r["presses"]) for r in rows),
            releases=sum(len(r["releases"]) for r in rows),
        ),
    )


def single(results, plans, pairs):
    assert len(results) == len(plans) == 1 and not pairs
    return dict(batches=1)


def report(description, folder, scorer):
    run_report(
        description,
        folder,
        "episodes.jsonl.xz",
        "study.json",
        capture,
        scorer,
        single,
        (
            "tasks",
            "physical",
            "completed",
            "guards",
            "respected",
            "false_finish",
            "presses",
            "releases",
        ),
    )


if __name__ == "__main__":
    report(__doc__, REPORT, grade)
