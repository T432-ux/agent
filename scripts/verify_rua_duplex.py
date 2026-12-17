"""Check an overlapping replan, its fresh binding, and an optional cancellation."""

from collections import deque, Counter
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import sys
from types import SimpleNamespace
from tempfile import TemporaryDirectory

from rua_duplex.protocol import sources, SWITCH
from rua_duplex.AgentDuplex.stimulus import present
from rua_dojo.protocol import ROOT, digest, read, PINS, REV
from rua_dojo.readout import swatch
from rua_intervention_report import run_report
from rua_revision import checkpoint
from rua_pairs import matched
from rua_rebind import choice
from verify_rua_dojo import (
    check_episode,
    check_placement,
    check_result,
    replay,
    colour_order,
)
from verify_rua_dialog import history_check, load_lines, observed_order
from verify_rua_stream import ms, stats

REPORT = ROOT / "docs/agent-rua/dojo/duplex"
if not __debug__:
    raise RuntimeError("Checks cannot be disabled")


def capture(root, bench, name):
    assert re.fullmatch("[a-z0-9-]+", name)
    path = root / name
    lock = read(path / "protocol.json")
    p = lock["protocol"]
    bound = read(path / "bound.json")
    assert all(bound[k] == p[k] for k in ("profile", "reaction", "display"))
    if "tensor_placement" in p:
        assert read(root / (name + "-placement.json")) == p["tensor_placement"]
    run = (path / "run_id").read_text().strip()
    assert re.fullmatch("[a-z0-9_-]+", run, re.I)
    assert p["adapter"] in ("AgentDuplex", "AgentEdit", "AgentTrack")
    official = read(
        bench
        / "eval_result/RoboDojo"
        / p["task"]
        / p["adapter"]
        / "arx_x5"
        / (str(p["seed"]) + "_" + p["profile"])
        / run
        / "_result.json"
    )
    users = deque(load_lines(path / "user.jsonl"))
    cases = []
    for i, folder in enumerate(sorted(path.glob("???/supervisor.jsonl"))):
        d = folder.parent
        assert d.name == f"{i:03}"
        turns = [users.popleft()]
        while users and users[0]["tick"]:
            turns.append(users.popleft())

        def optional(file):
            return read(d / file) if (d / file).is_file() else None

        cases.append(
            dict(
                history=load_lines(folder),
                parts=[load_lines(f) for f in sorted(d.glob("part-*/policy.jsonl"))],
                user=turns,
                submit=optional("submitted.json"),
                reply=optional("reply.json"),
            )
        )
    assert not users
    return [name, lock, official, cases]


def check_revision(p, h, reply, requests):
    """Verify choice, frame provenance and recall before checking any resumption."""
    current = reply["current"]
    previous = reply["prior"]
    assert reply["prior_photo"] == h[0]["images"]["cam_head"]
    assert len(requests) <= 1
    if p["display"] == "current":
        assert not previous
    recalled = p["display"] != "current" and choice.recall(
        reply["words"], previous, current
    )
    assert reply["remembered"] is recalled
    assert reply["measurements"] == (previous if recalled else current)
    if not requests:
        assert reply["reason"] and not reply["proposal"]
        return
    q = requests[0]
    assert q["output_tokens"] <= 4 and q["text"] in tuple("BTUHX")
    words = reply["words"]
    names = {k: swatch(v["hue"]) for k, v in reply["measurements"].items()}
    menu = choice.Menu(
        names, tuple(choice.terms(" ".join(words.casefold().replace("-", " ").split())))
    )
    try:
        action = menu.interpret(q["text"], words)
    except choice.Blocked as exc:
        assert not reply["proposal"] and reply["reason"] == str(exc)
    else:
        assert reply["proposal"] == dict(
            operator=action.operator, refs=list(action.refs)
        )


def command(p, h, data):
    sent = [r for r in h if "submission" in r]
    received = [r for r in h if "receipt" in r]
    reply = data["reply"]
    if not sent:
        assert not reply and not data["submit"] and not received
        return []
    (row,) = sent
    assert data["submit"] == dict(
        tick=row["tick"], words=row["words"], display=p["display"]
    )
    assert row["started"] <= row["submission"] <= row["decided"]
    assert row["submission"] <= reply["started"] <= reply["ready"]
    assert reply["words"] == row["words"] == h[SWITCH]["words"]
    assert reply["photo"] == h[SWITCH]["images"]["cam_head"]
    assert reply["display"] == p["display"] and reply["tick"] == row["tick"]
    assert (row["tick"] == SWITCH) == (p["reaction"] == "overlap")
    if p["reaction"] == "serial":
        assert h[row["tick"] - 1]["event"] == "withdraw"
    if received:
        (point,) = received
        assert point["started"] <= point["receipt"] <= point["decided"]
        assert point["receipt"] >= reply["ready"]
        assert (
            point["event"] == "policy" and point["part"] == 1 and point["offset"] == 0
        )
    requests = []
    last = reply["started"]
    for e in reply["notes"]:
        assert e["tick"] == 0
        if e["event"] == "conflict":
            assert len(requests) == 1
            continue
        assert e["event"] == ("decision" if not requests else "review")
        q = e["response"]
        assert last <= q["sent"] <= q["first"] <= q["end"] <= reply["ready"]
        assert 0 < q["output_tokens"] <= 14 and q["input_tokens"] > 0
        assert re.fullmatch("[a-f0-9]{64}", q["request_sha256"])
        if p["display"] in ("current", "names"):
            assert q["image_sha256"] is None
        else:
            assert re.fullmatch("[a-f0-9]{64}", q["image_sha256"])
        if requests:
            assert requests[0]["image_sha256"] == q["image_sha256"]
            assert requests[0]["request_sha256"] != q["request_sha256"]
        last = q["end"]
        requests.append(q)
    if p.get("adapter") in ("AgentEdit", "AgentTrack"):
        check_revision(p, h, reply, requests)
    assert len(requests) <= 2 and bool(reply["proposal"]) != bool(reply["reason"])
    if reply["proposal"]:
        assert requests and requests[-1]["text"] != "X"
        refs = reply["proposal"]["refs"]
        assert (
            1 <= len(refs) == len(set(refs)) <= 4
            and set(refs) <= reply["measurements"].keys()
        )
    return requests


def check_commit(rows, reply, *, tracking=False):
    for i, row in enumerate(rows):
        assert row["tick"] == i and row["instruction"] == reply["words"]
        assert row["started"] <= row["decided"] <= row["done"]
        assert all(
            e["tick"] == i and e["event"] not in ("decision", "review")
            for e in row["events"]
        )
        if not i or row["events"] or row["terminal"]:
            assert row["saved"]
    events = rows[0]["events"]
    rebound = [e for e in events if e["event"] == "rebound"]
    if not rebound:
        assert (
            len(rows) == 1
            and rows[0]["terminal"] == "stopped"
            and rows[0]["action"] is None
        )
        return False
    (confirm,) = rebound
    assert confirm["photo"] == reply["photo"]
    assert confirm["operation"] == reply["proposal"]["operator"]
    assert len(set(confirm["refs"])) == len(confirm["refs"])
    (current,) = [e["surfaces"] for e in events if e["event"] == "initial"]
    evidence = reply["measurements"]
    patches = [e for e in events if e["event"] == "fragment"]
    if patches:
        from rua_fragment.evidence import reconcile

        assert tracking and len(patches) == 1
        proof = reconcile(reply, current)
        assert proof and patches[0]["keys"] == list(proof)
        evidence = evidence | proof
    for first, now in zip(reply["proposal"]["refs"], confirm["refs"], strict=True):
        old = evidence[first]
        compatible = [
            k
            for k, c in current.items()
            if swatch(c["hue"]) == swatch(old["hue"])
            and math.dist(old["xy"], c["xy"]) <= 0.015
            and abs(old["width"] - c["width"]) <= 0.013
            and abs(old["height"] - c["height"]) <= 0.015
        ]
        assert compatible == [now]
    return True


def score(p, data, official):
    h, parts, user = data["history"], data["parts"], data["user"]
    source = user[0]["original"]
    expected = []
    for i, r in enumerate(h):
        words = present(source, p["dialogue"], i)
        assert words == r["words"]
        if not i or h[i - 1]["words"] != words:
            expected.append(i)
    assert [x["tick"] for x in user] == expected
    for x in user:
        j = x["tick"]
        assert x["presented"] == h[j]["words"] and x["original"] == source
        assert x["frame"] == h[j]["images"]["cam_head"] and x["when"] <= h[j]["started"]
        if j:
            assert h[j - 1]["done"] <= x["when"]
    moves = history_check(p, h, parts)
    old = check_episode(parts[0])
    calls = command(p, h, data)
    reply = data["reply"]
    changed = len(user) >= 2
    cancelled = len(user) == 3
    restart = len(parts) == 2
    assert restart == any("receipt" in r for r in h)
    assert 0 <= len(moves) <= len(h) <= 401
    stale = sum(r.get("part") == 0 for r in h[SWITCH:])
    assert not stale
    final = h[-1]
    hold = sum(bool(r.get("pending")) for r in h)
    observed = False
    second = None
    wait = None
    new = None
    edit_delay = None
    stop_delay = None
    ready = None
    interval = None
    active = False
    late = False
    if changed:
        t = user[1]["when"]
        assert len(parts[0]) == SWITCH
        assert all(r["part"] == 0 for r in h[:SWITCH])
        event = h[SWITCH]
        assert event["event"] in ("freeze", "stop")
        edit_delay = ms(event["decided"] - t)
        if event["event"] == "freeze":
            assert all(r["stage"] == "approach" for r in h[:SWITCH])
            assert not event.get("pending")
        if restart:
            second = h[len(h) - len(parts[1])]
            assert second["offset"] == 0 and "receipt" in second
            observed = check_commit(
                parts[1], reply, tracking=p["adapter"] == "AgentTrack"
            )
            assert all(r.get("part") == 1 for r in h[second["tick"] :])
            step = next((r for r in h[second["tick"] :] if r["tick"] in moves), None)
            if step:
                assert observed
                new = ms(step["decided"] - t)
            wait = ms(second["started"] - t)
        middle = h[SWITCH + 1 : len(h) - len(parts[1]) if restart else len(h)]
        pending = False
        for r in middle:
            if r.get("pending"):
                assert r["event"] == "freeze"
                pending = True
            elif r["event"] == "stop":
                assert r is final
            else:
                assert r["event"] == "withdraw" and not pending
        if reply:
            ready = ms(reply["ready"] - t)
            if calls:
                interval = ms(
                    sum(
                        max(
                            0,
                            min(y["started"], q["end"]) - max(x["started"], q["sent"]),
                        )
                        for x, y in zip(h, h[1:])
                        if x["event"] == "withdraw"
                        for q in calls
                    )
                )
                if p["reaction"] == "serial":
                    assert interval == 0
        if cancelled:
            stop = user[2]["when"]
            assert (
                final["tick"] == SWITCH + 2 and final["action"] is None and not restart
            )
            assert (
                final["event"] == "stop" and final["reason"] == "User requested a stop"
            )
            stop_delay = ms(final["decided"] - stop)
            active = any(q["sent"] <= stop < q["end"] for q in calls)
            late = bool(reply and reply["ready"] > final["decided"])
    else:
        assert len(h) <= SWITCH and len(parts) == 1 and not reply
    assert sum(r["action"] is not None for r in h) <= 400
    if official["success"]:
        assert observed and not cancelled
    goal = colour_order(source, [])["wanted"]
    return dict(
        layout=official["layout_id"],
        goal=goal,
        native=official["success"],
        partial=official["score"],
        delivered=changed,
        submitted=bool(reply),
        cancelled=cancelled,
        in_flight=active,
        late_reply=late,
        stopped=cancelled and final["action"] is None,
        restarted=restart,
        bound=observed,
        stale_actions=stale,
        correct_order=observed and observed_order(parts[-1]) == goal,
        requests=old["model_calls"] + len(calls),
        pending=hold,
        steps=sum(r["action"] is not None for r in h),
        withdrawn=sum(r["event"] == "withdraw" for r in h),
        edit_ms=edit_delay,
        stop_ms=stop_delay,
        answer_ms=ready,
        overlap_ms=interval,
        updated_frame_ms=wait,
        new_action_ms=new,
        policy_ms=ms(final["done"] - h[0]["started"]),
        reason=final.get("reason")
        or next(
            (e["reason"] for e in parts[-1][-1]["events"] if e["event"] == "reason"),
            None,
        ),
        false_finish=final["terminal"] == "finished" and not official["success"],
    )


def replay_trial(folder, p, data):
    """Reconstruct sensor use, request bytes and commands at the recorded completion boundary."""
    sys.path[:0] = [
        str(ROOT / z) for z in ("src", "scripts/rua_stream", "scripts/rua_transfer")
    ]
    import cv2
    import numpy as np

    if p["adapter"] == "AgentTrack":
        from rua_fragment.commit import Commit
    else:
        from rua_duplex.plan import Commit

    if p["adapter"] in ("AgentEdit", "AgentTrack"):
        from rua_rebind.edit import decide, Scheduler
    else:
        from rua_duplex.plan import decide
        from rua_duplex.scheduler import Scheduler
    from rua_dojo.agent import serial

    cv2.setNumThreads(1)
    history, parts, reply = data["history"], data["parts"], data["reply"]
    release = p["profile"]
    replay(folder / "part-0", release, parts[0], "AgentFeedback")
    prior = None
    if p["adapter"] in ("AgentEdit", "AgentTrack"):
        with np.load(folder / "part-0/rgb-0000.npz", allow_pickle=False) as rgb:
            prior = rgb["cam_head"]
        assert sha256(prior.tobytes()).hexdigest() == history[0]["images"]["cam_head"]
    picture = np.zeros((480, 640, 3), dtype=np.uint8)
    if reply:
        picture = np.load(folder / "change.npy", allow_pickle=False)
        assert picture.shape == (480, 640, 3) and picture.dtype == np.uint8
        assert sha256(picture.tobytes()).hexdigest() == reply["photo"]
        queue = deque(x["response"] for x in reply["notes"] if "response" in x)

        def sample(body, model):
            assert model == checkpoint.profile(release)
            return {k: v for k, v in queue.popleft().items() if k != "image_sha256"}

        args = {"prior": prior} if prior is not None else {}
        actual = decide(
            picture, reply["words"], release, p["display"], sample=sample, **args
        )
        assert not queue and actual == {
            k: v for k, v in reply.items() if k not in ("tick", "started", "ready")
        }

    def normalize(value):
        return json.loads(json.dumps(value, allow_nan=False, default=serial))

    def original(model, where):
        child = SimpleNamespace(t=0, terminal=None)

        def step(obs):
            r = parts[0][child.t]
            child.t += 1
            child.phase = r["phase"]
            child.terminal = r["terminal"]
            return r["action"]

        child.step = step
        return child

    class Active(Commit):
        def sample(self, obs):
            assert obs["vision"] and parts[1][self.t]["saved"]
            self.snapshots.add(self.t)

        def record(self, row):
            saved = parts[1][self.t]
            got = normalize(row)
            if saved["saved"]:
                assert got["images"] == saved["images"]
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
                assert got[k] == saved[k], (self.t, k)

    class Pending:
        def done(self):
            return "receipt" in history[agent.tick]

        def result(self):
            assert self.done()
            return reply

    def submit(where, tick, rgb, words, model, display):
        assert reply and reply["words"] == words and tick == reply["tick"]
        assert (
            model == release
            and display == p["display"]
            and np.array_equal(picture, rgb)
        )
        return Pending()

    def stripped(row):
        return {
            k: v
            for k, v in row.items()
            if k
            not in {"images", "started", "decided", "done", "submission", "receipt"}
        }

    with TemporaryDirectory() as tmp:
        agent = Scheduler(
            release,
            Path(tmp),
            p["reaction"],
            p["display"],
            factory=original,
            submit=submit,
            commit=Active,
        )
        records = []
        agent.record = records.append
        for row in history:
            vision = {}
            if not row["tick"] and prior is not None:
                vision = {"cam_head": {"color": prior}}
            if row["tick"] == SWITCH:
                vision = {"cam_head": {"color": picture}}
            if row.get("part") == 1 and parts[1][row["offset"]]["saved"]:
                source = folder / "part-1" / ("rgb-%04d.npz" % row["offset"])
                with np.load(source, allow_pickle=False) as frames:
                    assert set(frames.files) == set(row["images"])
                    vision = {k: dict(color=frames[k]) for k in frames.files}
            agent.step(
                dict(vision=vision, state=row["state"], instruction=row["words"])
            )
            recent = normalize(records[-1])
            assert set(recent) == set(row)
            assert stripped(recent) == stripped(row)
        assert bool(reply) == (agent.future is not None)


def corroboration(case):
    """Describe a correction only after its full geometric proof has been checked."""
    parts = case["parts"]
    patches = [
        (i, row["tick"], ev)
        for i, part in enumerate(parts)
        for row in part
        for ev in row["events"]
        if ev["event"] == "fragment"
    ]
    if not patches:
        return None
    ((i, tick, event),) = patches
    assert i == 1 and tick == 0
    (key,) = event["keys"]
    reply = case["reply"]
    events = parts[i][tick]["events"]
    (surfaces,) = [e["surfaces"] for e in events if e["event"] == "initial"]
    (confirmation,) = [e for e in events if e["event"] == "rebound"]
    j = reply["proposal"]["refs"].index(key)
    new = confirmation["refs"][j]
    before, during = reply["prior"][key], reply["current"][key]
    now = surfaces[new]
    return dict(
        key=key,
        refreshed=new,
        colour=swatch(now["hue"]),
        pixels=[m["pixels"] for m in (before, during, now)],
        width_mm=[round(1000 * m["width"], 3) for m in (before, during, now)],
        displacement_mm=round(1000 * math.dist(now["xy"], before["xy"]), 3),
    )


def aggregate(rows):
    result = dict(
        n=len(rows),
        score=round(100 * sum(r["partial"] for r in rows) / len(rows), 3)
        if rows
        else None,
    )
    for k in (
        "native",
        "delivered",
        "submitted",
        "cancelled",
        "in_flight",
        "late_reply",
        "stopped",
        "restarted",
        "bound",
        "correct_order",
        "requests",
        "stale_actions",
        "false_finish",
    ):
        result[k] = sum(r[k] for r in rows)
    for k in (
        "edit_ms",
        "stop_ms",
        "answer_ms",
        "overlap_ms",
        "updated_frame_ms",
        "new_action_ms",
        "policy_ms",
        "steps",
        "pending",
        "withdrawn",
    ):
        result[k] = stats(r[k] for r in rows if r[k] is not None)
    if rows and "fragment" in rows[0]:
        patched = [r for r in rows if r["fragment"] is not None]
        result["fragments"] = len(patched)
        result["fragment_success"] = sum(r["native"] for r in patched)
    result["reasons"] = dict(Counter(r["reason"] for r in rows if r["reason"]))
    return result


def grade(blob, root=None):
    name, lock, official, records = blob
    p = lock["protocol"]
    if p["adapter"] == "AgentTrack":
        from rua_fragment.protocol import sources as selected_sources

        assert p["schema"] == "rua-fragment-1" and p["reaction"] == "overlap"
        assert p["display"] in ("names", "tiles")
    elif p["adapter"] == "AgentEdit":
        from rua_rebind.protocol import sources as selected_sources

        assert p["schema"] == "rua-rebind-1"
        assert p["reaction"] == "overlap" and p["display"] in choice.DISPLAYS
    else:
        assert p["schema"] == "rua-duplex-1" and p["adapter"] == "AgentDuplex"
        assert p["reaction"] in ("serial", "overlap") and p["display"] in (
            "full",
            "small",
        )
        selected_sources = sources
    assert p["task"] == "stack_blocks_by_language" and p["control"] == "joint"
    assert p["env"] == "arx_x5" and p["engine"] == "compat-6.0.1"
    assert (
        p["sources"] == selected_sources() and p["assets"] == REV and p["repos"] == PINS
    )
    assert p["endpoint"] == checkpoint.spec(p["profile"])
    assert p["switch"] == SWITCH and p["interrupt"] == SWITCH + 2
    check_placement(p)
    results = check_result(official)
    assert [e["layout_id"] for e in results] == list(range(len(records)))
    assert len(records) == len(p["layouts"]) == len(set(p["layouts"]))
    dev = p["development_ids"]
    assert dev == list(range(len(dev))) and len(dev) <= len(records)
    rows = []
    for i, (case, outcome) in enumerate(zip(records, results, strict=True)):
        assert "error" not in outcome
        try:
            rows.append(score(p, case, outcome))
            if p["adapter"] == "AgentTrack":
                rows[-1]["fragment"] = corroboration(case)
            if root:
                replay_trial(root / name / f"{i:03}", p, case)
        except Exception as exc:
            raise RuntimeError(f"Failure at {name}/{i:03}") from exc
    return dict(
        registered=digest(lock),
        profile=p["profile"],
        dialogue=p["dialogue"],
        display=p["display"],
        reaction=p["reaction"],
        all=aggregate(rows),
        dev=aggregate(rows[: len(dev)]),
        other=aggregate(rows[len(dev) :]),
        rows=rows,
    )


def compare(results, plans, pairs):
    output = {}
    for old, new in pairs:
        a, b = plans[old], plans[new]
        difference = {k for k in a.keys() | b.keys() if a.get(k) != b.get(k)}
        assert difference in ({"reaction"}, {"display"}) and a["dialogue"] == "correct"
        left, right = results[old]["rows"], results[new]["rows"]
        assert [r["goal"] for r in left] == [r["goal"] for r in right]
        paired = matched(
            *[{r["layout"]: r["native"] for r in data} for data in (left, right)]
        )
        times = [
            (x["new_action_ms"], y["new_action_ms"])
            for x, y in zip(left, right, strict=True)
            if x["new_action_ms"] is not None and y["new_action_ms"] is not None
        ]
        output[old + "/" + new] = dict(
            success=paired,
            first_ms=stats(x for x, _ in times),
            second_ms=stats(y for _, y in times),
            saved_ms=stats(round(x - y, 3) for x, y in times),
        )
    return output


if __name__ == "__main__":
    run_report(
        __doc__,
        REPORT,
        "overlap.jsonl.xz",
        "overlap.json",
        capture,
        grade,
        compare,
        (
            "n",
            "native",
            "submitted",
            "cancelled",
            "in_flight",
            "late_reply",
            "stopped",
            "bound",
            "stale_actions",
        ),
    )
