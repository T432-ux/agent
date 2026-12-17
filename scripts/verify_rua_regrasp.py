"""Check every simulated request, applied joint vector, wrist verdict and retry."""

from collections import Counter, deque
from hashlib import sha256
import sys
import json
import math
import re

from rua_dojo.protocol import ROOT, digest, read
from rua_dojo.records import slots, capture as policy
from rua_intervention_report import run_report
from rua_regrasp.AgentRegrasp.stimulus import DELAY
from rua_regrasp.protocol import sources
from verify_rua_dojo import grade as baseline, channels, ms, stats, CAMERAS

if not __debug__:
    raise RuntimeError("Need normal assertions")
REPORT = ROOT / "docs/agent-rua/dojo/regrasp"


def replay(path, model, rows, adapter, *, recovery):
    """Recalculate requests and actions. Images are needed at visual events only."""
    sys.path[:0] = [
        str(ROOT / p) for p in ("src", "scripts/rua_stream", "scripts/rua_transfer")
    ]
    import numpy as np
    import cv2
    from rua_dojo.agent import serial

    assert adapter == "AgentRegrasp" and recovery in ("retry", "watch")
    from rua_regrasp.controller import Controller
    from rua_dojo_follow.controls import packet

    cv2.setNumThreads(1)
    q = deque(
        (e["event"], e["response"])
        for r in rows
        for e in r["events"]
        if e["event"] in ("decision", "review")
    )

    def decide(rgb, items, words, profile, style="menu"):
        body, photo = packet(rgb, items, words, profile, style=style)
        raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        role, reply = q.popleft()
        assert role == ("decision" if style == "menu" else "review")
        assert [photo, sha256(raw).hexdigest()] == [
            reply["image_sha256"],
            reply["request_sha256"],
        ]
        return reply

    class Replay(Controller):
        def sample(self, obs):
            assert obs["vision"] and rows[self.t]["saved"]
            self.snapshots.add(self.t)

        def record(self, row):
            origin = rows[self.t]
            recorded = json.loads(json.dumps(row, default=serial, allow_nan=False))
            for k in (
                "tick",
                "phase",
                "instruction",
                "saved",
                "state",
                "events",
                "action",
                "terminal",
            ):
                assert recorded[k] == origin[k], (path, self.t, k)
            if origin["saved"]:
                assert row["images"] == origin["images"]

    def review(*args):
        return decide(*args, style="review")

    agent = Replay(model, path, decide=decide, reconsider=review, recovery=recovery)
    for r in rows:
        vision = {}
        if r["saved"]:
            with np.load(path / f"rgb-{r['tick']:04d}.npz", allow_pickle=False) as data:
                assert set(data.files) == CAMERAS
                for name in CAMERAS:
                    frame = data[name]
                    assert frame.shape == (480, 640, 3) and frame.dtype == np.uint8
                    vision[name] = {"color": frame}
        agent.step(dict(state=r["state"], instruction=r["instruction"], vision=vision))
    assert not q


def capture(root, bench, tag):
    assert re.fullmatch("[a-z0-9-]+", tag)
    folder = root / tag
    lock = read(folder / "protocol.json")
    p = lock["protocol"]
    endpoint = read(folder / "bound.json")
    assert endpoint["profile"] == p["profile"] and endpoint["recovery"] == p["recovery"]
    if "tensor_placement" in p:
        assert read(root / (tag + "-placement.json")) == p["tensor_placement"]
    run = (folder / "run_id").read_text().strip()
    assert re.fullmatch("[a-zA-Z0-9_-]+", run)
    judge = (
        bench
        / "eval_result"
        / "RoboDojo"
        / p["task"]
        / "AgentRegrasp"
        / "arx_x5"
        / f"{p['seed']}_{p['profile']}"
        / run
        / "_result.json"
    )
    histories = [policy(f) for f in slots(folder)]
    records = []
    for i, f in enumerate(sorted((folder / "applied").glob("*.jsonl"))):
        assert f.stem == f"{i:03d}"
        records.append(list(map(json.loads, f.read_bytes().splitlines())))
    assert len(records) == len(histories)
    return [tag, lock, read(judge), histories, records]


def equal(a, b):
    return all(
        math.isclose(x, y, rel_tol=0, abs_tol=2e-7) for x, y in zip(a, b, strict=True)
    )


def applied(mode, h, records):
    """Derive the allowed difference from raw requests without importing the driver."""
    assert mode in ("normal", "delay")
    hands = ("left_ee_joint_state", "right_ee_joint_state")
    actions = [r for r in h if r["action"] is not None]
    selected = None
    first = None
    armed = mode == "delay"
    changes = []
    for tick, (row, record) in enumerate(zip(actions, records, strict=True)):
        assert record["tick"] == tick == row["tick"]
        actual = record["action"]
        channels(actual, observed=False)
        requested = row["action"]
        assert requested.keys() == actual.keys()
        close = [k for k in hands if requested[k][0] < 0.9]
        if armed and first is None and close:
            (selected,) = close
            first = tick
        if first is not None and (tick - first >= DELAY or selected not in close):
            armed = False
        altered = selected if armed else None
        assert altered == record["changed"]
        if altered:
            changes.append(tick)
        for key in actual:
            assert equal(actual[key], [1.0] if key == altered else requested[key])
    return changes


def verdict(ev):
    assert ev["verdict"] in ("rest", "held", "unknown")
    if "reason" in ev:
        assert ev["verdict"] == "unknown" and ev["reason"]
        return "unknown"
    s = ev["signals"]
    assert len(s) == 2 and re.fullmatch("[0-9a-f]{64}", ev["patch"])
    for proof in s:
        for label in ("held", "rest"):
            q = proof[label]
            assert 0 <= q["hit"] <= q["pixels"] and q["pixels"] >= 64
            assert q["hit"] / q["pixels"] == q["share"]
        assert proof["held"]["share"] - proof["rest"]["share"] == proof["margin"]
    near = [x["held"]["share"] for x in s]
    far = [x["rest"]["share"] for x in s]
    up = any(x >= 0.50 and x - y >= 0.25 for x, y in zip(near, far, strict=True))
    down = any(x <= 0.15 and y >= 0.56 for x, y in zip(near, far, strict=True))
    clear = max(near) <= 0.35 or (near[0] <= 0.08 and far[0] >= 0.70)
    difference = ev["change"]
    match = difference[0] <= 16 and difference[1] <= 44
    expected = (
        "held"
        if up and not down
        else "rest"
        if down and not up and clear and match
        else "unknown"
    )
    assert ev["verdict"] == expected
    return expected


def episode(p, rows, log, official):
    changes = applied(p["pinch"], rows, log)
    notes = [q for r in rows for q in r["events"]]
    tests = [x for x in notes if x["event"] == "wrist"]
    retry = [x for x in notes if x["event"] == "retry"]
    labels = [verdict(x) for x in tests]
    assert len(retry) <= 1 and len(official["instructions"]) == 1
    if p["recovery"] == "watch":
        assert not retry and all(e["stage"] == "initial" for e in tests)
    if changes and tests:
        assert changes[0] < tests[0]["tick"]
    triggered = None
    for i, e in enumerate(tests):
        if e["stage"] == "initial":
            if p["recovery"] == "retry" and labels[i] != "held":
                assert not any(
                    q["event"] == "lift" and q["tick"] == e["tick"] for q in notes
                )
            continue
        assert p["recovery"] == "retry" and i and not triggered
        prev = {"repeat": "initial", "clear": "repeat", "result": "clear"}
        assert prev[e["stage"]] == tests[i - 1]["stage"]
        assert labels[i - 1] == "rest" and tests[i - 1]["tick"] < e["tick"]
        if e["stage"] == "result":
            triggered = e
    if retry:
        k = retry[0]["tick"]
        double = next(
            i for i, x in enumerate(tests) if x["tick"] == k and x["stage"] == "repeat"
        )
        assert tests[double]["verdict"] == "rest"
        assert rows[k]["phase"] == "reopen"
    else:
        assert not any(x["stage"] in ("clear", "result") for x in tests)
    again = next((r["tick"] for r in rows if r["phase"] == "relower"), None)
    if again is not None:
        assert retry and any(
            x["tick"] == again and x["verdict"] == "rest" and x["stage"] == "clear"
            for x in tests
        )
    restored = bool(triggered and triggered["verdict"] == "held")
    first = next((x for x in notes if x["event"] == "lift"), None)
    local = bool(
        tests
        and first
        and first["tick"] == tests[0]["tick"]
        and first["seen"]
        and first["elevated"]
    )
    return dict(
        id=official["layout"],
        goal=official["instructions"][0],
        native=official["native"],
        partial=official["partial_credit"],
        changed=changes,
        first=labels[0] if labels else None,
        first_check=tests[0]["tick"] if tests else None,
        forwarded=local,
        retry=bool(retry),
        repeated=again is not None,
        restored=restored,
        recovered=restored and official["native"],
        false_finish=official["terminal"] == "finished" and not official["native"],
        latency_ms=ms(
            rows[triggered["tick"]]["decided"]
            - rows[tests[tests.index(triggered) - 3]["tick"]]["started"]
        )
        if triggered
        else None,
        reason=official["reason"],
        steps=official["steps"],
    )


def aggregate(rows):
    return dict(
        n=len(rows),
        native=sum(r["native"] for r in rows),
        partial=round(100 * sum(r["partial"] for r in rows) / len(rows), 4),
        affected=sum(bool(r["changed"]) for r in rows),
        full_delay=sum(len(r["changed"]) == DELAY for r in rows),
        checks=dict(Counter(r["first"] or "missing" for r in rows)),
        forwarded=sum(r["forwarded"] for r in rows),
        **{
            key: sum(r[key] for r in rows)
            for key in ("retry", "repeated", "restored", "recovered", "false_finish")
        },
        elapsed_ms=stats(r["latency_ms"] for r in rows),
    )


def grade(blob, root=None):
    tag, lock, official, histories, logs = blob
    p = lock["protocol"]
    assert p["schema"] == "rua-regrasp-1" and p["adapter"] == "AgentRegrasp"
    assert p["recovery"] in ("watch", "retry") and p["delay"] == DELAY == 11
    assert p["sources"] == sources()
    result = baseline(p, official, histories)
    assert (
        result["aligned"] and not result["extra"] and not result["requested"]["missing"]
    )
    rows = []
    for i, (h, log, diag) in enumerate(
        zip(histories, logs, result["attempts"], strict=True)
    ):
        assert isinstance(h, list)
        if root:
            replay(
                root / tag / f"{i:03d}",
                p["profile"],
                h,
                p["adapter"],
                recovery=p["recovery"],
            )
        rows.append(episode(p, h, log, diag))
    return dict(registered=digest(lock), all=aggregate(rows), rows=rows)


def compare(results, plans, pairs):
    analysis = {}
    for left, right in pairs:
        a, b = plans[left], plans[right]
        diff = {k for k in a.keys() | b.keys() if a.get(k) != b.get(k)}
        assert diff in ({"pinch"}, {"recovery"})
        first, second = [results[k]["rows"] for k in (left, right)]
        assert [(r["id"], r["goal"]) for r in first] == [
            (r["id"], r["goal"]) for r in second
        ]
        bins = Counter(
            f"{int(x['native'])}{int(y['native'])}"
            for x, y in zip(first, second, strict=True)
        )
        n = bins["01"] + bins["10"]
        tail = sum(math.comb(n, j) for j in range(min(bins["01"], bins["10"]) + 1))
        analysis[left + "/" + right] = dict(
            n=len(first),
            bins=dict(bins),
            delta_pp=round(100 * (bins["01"] - bins["10"]) / len(first), 3),
            paired_p=min(1, 2 * tail / (2**n)),
        )
    return analysis


if __name__ == "__main__":
    run_report(
        __doc__,
        REPORT,
        "trials.jsonl.xz",
        "study.json",
        capture,
        grade,
        compare,
        (
            "n",
            "native",
            "affected",
            "checks",
            "forwarded",
            "repeated",
            "restored",
            "recovered",
            "false_finish",
        ),
    )
