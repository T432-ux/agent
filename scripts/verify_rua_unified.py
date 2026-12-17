"""Audit mixed LIBERO runs. All labels and object poses stay on the evaluator side."""

import argparse
from collections import Counter, deque
from contextlib import ExitStack
from hashlib import sha256
import json
import lzma
import math
from pathlib import Path
import random
import re
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from rua_runs import restarts
from rua_revision import checkpoint
from verify_rua_compact import raw_group
from verify_rua_affordance import check_claim, subjects
from verify_rua_stream import ROOT, check_restart, ms, stats
from verify_rua_transfer import digest, fingerprint, read

if not __debug__:
    raise RuntimeError("Run Python without -O")

REPORT = ROOT / "docs/agent-rua/unified"
ARCHIVE = "episodes.jsonl.xz"
SMALL = ("libero_spatial", "libero_10", "libero_goal", "libero_object")
PILOT = (6, 7, 8, 10, 11, 19, 20, 22, 23, 27, 29, 39, 43, 70)
SEEN = set(PILOT) | {35, 38, 46, 47, 51, 52, 60, 65, 77}
HOLD = [0] * 6 + [-1]
HORIZON = 520


def order(part):
    if part == "dev":
        cases = [("libero_90", i, 0) for i in PILOT]
        cases += [(SMALL[0], i, 0) for i in (0, 4, 8)]
        cases += [(SMALL[3], i, 0) for i in (0, 7)]
        cases += [(SMALL[1], i, 0) for i in (0, 1, 7)]
    elif part == "transfer":
        cases = [("libero_90", i, 0) for i in sorted(set(range(90)) - SEEN)]
    elif re.fullmatch(r"extra-[0-4][0-9]", part):
        j = int(part[-2:])
        tasks = sorted(SEEN - set(PILOT)) if not j else range(90)
        cases = [("libero_90", i, j) for i in tasks]
        random.Random(70321 + j).shuffle(cases)
        return cases
    else:
        assert re.fullmatch(r"mixed-[0-4][05]", part)
        k = int(part[-2:])
        cases = [(s, i, j) for s in SMALL for i in range(10) for j in range(k, k + 5)]
    random.Random(70321).shuffle(cases)
    return cases


DEV_IDS = set(order("dev"))


def finite(xs, n):
    return len(xs) == n and all(math.isfinite(x) for x in xs)


def check_request(q, start, end, limit):
    assert start <= q["sent"] <= q["first"] <= q["end"] <= end
    assert 0 < q["output_tokens"] <= limit and q["input_tokens"] > 0
    assert re.fullmatch("[0-9a-f]{64}", q["request_sha256"])
    assert q["text"]


def check_holds(rows, phase, start, holds, end):
    assert len(rows) == len(holds)
    last = start
    for i, (c, (a, b)) in enumerate(zip(rows, holds, strict=True), 1):
        assert c["phase"] == phase and c["action"] == HOLD
        assert last <= a <= b <= end and start + 50_000_000 * i <= a
        last = b


def check_tool(tool, sub, start, end, length, proposal=None):
    assert sub["status"] in (
        "abstained",
        "measurement",
        "Refusal",
        "MotionStop",
        "verified",
        "unconfirmed",
        "BudgetStop",
    )
    assert len(sub["requests"]) <= 1
    if tool == "X":
        assert sub == dict(
            status="abstained", reason="No suitable capability", requests=[]
        )
        return
    if "begin" in sub:
        assert start <= sub["begin"] <= sub["end"] <= end
    if sub["requests"]:
        (q,) = sub["requests"]
        assert sub["begin"] <= sub["submitted"] <= sub["answer"] <= sub["end"]
        check_request(
            q, sub["submitted"], sub["answer"], {"A": 18, "B": 24, "R": 12}[tool]
        )
        assert re.fullmatch("[0-9a-f]{64}", q["image_sha256"])
        if q["text"] == "X":
            assert sub["status"] == "abstained"
    if sub["status"] == "BudgetStop":
        assert length == HORIZON
    if sub["status"] != "verified":
        return
    assert (sub["requests"] or proposal) and not sub["reason"]
    if tool == "A":
        assert ".".join(sub["program"]) == (proposal or q["text"])
        check_claim(sub["program"], sub["segments"])
        assert sub["segments"][-1]["observation"] == length
    elif tool == "R":
        e = sub["evidence"]
        assert sub["route"] and sub["marks"] and sub["refs"]
        assert (
            e["confirmed"]
            and e["vacated"]
            and len(e["matched"]) == 1
            and e["step"] == length
        )
    else:
        assert len(sub["actions"]) == len(sub["choice"]) - 1 in (1, 2)
        for source, a in zip(sub["choice"][:-1], sub["actions"], strict=True):
            assert a["source"] == source and a["receiver"] == sub["choice"][-1]
            assert a["evidence"]["supported"] and a["marks"][-1]["phase"] == "released"
            assert a["after"] and a["dispatched"]


def check_desk(turn):
    from types import SimpleNamespace
    from rua_palette.controls import affordances, interpret

    q = turn["request"]
    tool = turn["tool"]
    scene = turn["measured"]
    assert turn["step"] == scene["step"]
    assert not turn["failure"] or not scene["items"]
    assert turn["notes"] and turn["picture"]
    if tool == "A":
        parts = {k: SimpleNamespace(**p) for k, p in scene["items"].items()}
        assert q["text"] != "X" and not turn["outcome"]["requests"]
        assert turn["code"] == interpret(q["text"], affordances(parts, scene["table"]))
        if turn["feedback"] and q["text"] == turn["feedback"]["tool"]:
            assert (
                not turn["moved"]
                and turn["outcome"]["reason"] == "Repeated rejected proposal"
            )
    else:
        assert q["text"] == {"B": "bin", "R": "rim", "X": "X"}[tool]
        assert turn["code"] is None
        assert not turn["feedback"] or q["text"] != turn["feedback"]["tool"]


def score(t, data, allowed, *, desk=False):
    p, tr, j = data
    assert p["instruction"] == t["language"] and j["identity"] == t
    cs, frames, states = tr["controls"], tr["frames"], j["native_trace"]
    n = len(cs)
    assert 10 <= n <= HORIZON and len(states) == n + 1 and allowed
    for k, sample in enumerate(states):
        assert sample["step"] == k and type(sample["native"]) is bool
        assert sample["poses"].keys() == states[0]["poses"].keys()
        assert all(finite(pos, 3) for pos in sample["poses"].values())
    for k, c in enumerate(cs):
        assert c["step"] == k + 1 and finite(c["action"], 7) and finite(c["proprio"], 8)
        assert max(map(abs, c["action"])) <= 1
        if k < 10:
            assert c["phase"] == "settle" and c["action"] == HOLD
    exposure = "initial" if desk else "survey"
    assert frames[0]["step"] == 10 and frames[0]["reason"] == exposure
    for i, f in enumerate(frames):
        assert f["name"] == f"frame-{i:02d}.npz" and 10 <= f["step"] <= n
        assert re.fullmatch("[0-9a-f]{64}", f["fingerprint"])
        assert not i or f["step"] >= frames[i - 1]["step"]
    turns = p["turns"]
    assert 1 <= len(turns) <= 2
    assert [f["step"] for f in frames if f["reason"] == exposure] == [
        a["step"] for a in turns
    ]
    prev, pos, feedback = p["begin"], 10, None
    requests = []
    holds = 0
    for i, turn in enumerate(turns):
        tool = turn["tool"]
        assert tool in ("A", "B", "R", "X") and turn["feedback"] == feedback
        assert turn["step"] == pos and (
            desk or not feedback or feedback["tool"] != tool
        )
        assert prev <= turn["begin"] <= turn["end"] <= turn["finished"] <= p["end"]
        assert re.fullmatch("[0-9a-f]{64}", turn["picture"])
        q = turn["request"]
        if desk:
            check_desk(turn)
        else:
            assert q["text"] == tool and "code" not in turn
        check_request(q, turn["begin"], turn["end"], 18 if desk else 4)
        requests.append(q)
        h = len(turn["holds"])
        check_holds(
            cs[pos : pos + h], "select", turn["begin"], turn["holds"], turn["end"]
        )
        pos += h
        sub = turn["outcome"]
        assert sub.get("instruction", t["language"]) == t["language"]
        assert 0 <= turn["steps"] <= n - pos
        last = pos + turn["steps"]
        check_tool(tool, sub, turn["end"], turn["finished"], last, turn.get("code"))
        requests.extend(sub["requests"])
        wait = len(sub.get("holds", []))
        if wait:
            check_holds(
                cs[pos : pos + wait],
                "infer",
                sub["submitted"],
                sub["holds"],
                sub["answer"],
            )
        holds += h + wait
        pos += wait
        assert pos <= last and (last > pos) == turn["moved"] == (
            turn["dispatched"] is not None
        )
        if turn["moved"]:
            if desk and tool == "A":
                assert sub["begin"] <= turn["dispatched"] <= sub["end"]
            else:
                assert (
                    sub["requests"]
                    and sub["answer"] <= turn["dispatched"] <= sub["end"]
                )
            assert tool != "X" and all(
                c["phase"] not in ("settle", "select", "infer") for c in cs[pos:last]
            )
        else:
            assert sub["status"] != "verified"
        can_retry = (
            tool != "X"
            and not turn["moved"]
            and sub["status"] in ("measurement", "Refusal")
            and bool(sub["reason"])
            and all(q["text"] != "X" for q in sub["requests"])
        )
        if i == 0:
            assert (len(turns) == 2) == can_retry
        feedback = dict(tool=turn["request"]["text"], reason=sub["reason"])
        prev, pos = turn["finished"], last
    assert pos == n
    others = {}
    for key, initial in states[10]["poses"].items():
        name = key.removesuffix("_pos")
        if any(x == name or x.startswith(name + "_") for x in allowed):
            continue
        d = max(math.dist(o["poses"][key], initial) for o in states[10:])
        if d > 0.015:
            others[key] = round(d, 6)
    stable = all(o["native"] for o in states[-10:])
    ok = states[-1]["native"]
    confirmed = sub["status"] == "verified"
    complete = confirmed and stable and not others
    revised = len(turns) == 2
    return dict(
        suite=t["suite"],
        index=t["index"],
        state=t["state"],
        language=t["language"],
        pilot=(t["suite"], t["index"], t["state"]) in DEV_IDS,
        route="".join(c["tool"] for c in turns),
        text=[q["text"] for q in requests],
        requests=len(requests),
        input_tokens=sum(q["input_tokens"] for q in requests),
        output_tokens=sum(q["output_tokens"] for q in requests),
        moved=turn["moved"],
        revised=revised,
        recovered=revised and complete,
        refusal=turns[0]["outcome"]["reason"] if revised else None,
        status=sub["status"],
        reason=sub["reason"],
        confirmed=confirmed,
        initially=states[10]["native"],
        native=ok,
        stable=stable,
        complete=complete,
        ever=any(row["native"] for row in states[10:]),
        native_at_230=states[min(n, 230)]["native"],
        native_at_280=states[min(n, 280)]["native"],
        by_280=complete and n <= 280,
        false_confirmation=confirmed and not ok,
        wrong_motion=bool(others),
        others=others,
        steps=n,
        holds=holds,
        first_tool_ms=ms(turns[0]["end"] - p["begin"]),
        first_action_ms=ms(turn["dispatched"] - p["begin"]) if turn["moved"] else None,
        elapsed_ms=ms(p["end"] - p["begin"]),
    )


def aggregate(rows):
    out = dict(n=len(rows))
    for k in (
        "pilot",
        "requests",
        "input_tokens",
        "output_tokens",
        "moved",
        "revised",
        "recovered",
        "confirmed",
        "initially",
        "native",
        "stable",
        "complete",
        "ever",
        "native_at_230",
        "native_at_280",
        "by_280",
        "false_confirmation",
        "wrong_motion",
    ):
        out[k] = sum(r[k] for r in rows)
    for k in ("steps", "holds", "first_tool_ms", "first_action_ms", "elapsed_ms"):
        out[k] = stats(r[k] for r in rows)
    out["routes"] = dict(Counter(r["route"] for r in rows))
    out["statuses"] = dict(Counter(r["status"] for r in rows))
    out["reasons"] = dict(
        Counter(r["reason"] or r["status"] for r in rows if not r["complete"])
    )
    return out


def canonical(item):
    """Strip only measured local wall times, and compare all decisions and evidence."""
    if isinstance(item, list):
        return [canonical(x) for x in item]
    if isinstance(item, dict):
        cleaned = {}
        for k, v in item.items():
            if (
                k
                in (
                    "begin",
                    "end",
                    "answer",
                    "submitted",
                    "camera",
                    "dispatched",
                    "finished",
                    "verified_at",
                )
                and type(v) is int
            ):
                cleaned[k] = "time"
            elif k == "holds":
                cleaned[k] = len(v)
            else:
                cleaned[k] = canonical(v)
        return cleaned
    return item


def replay(t, data, v):
    """Reconstruct the sensors, bounded calls, refusal paths and each command, offline."""
    import commands
    import controller
    import cycle
    import decide
    import paired_control
    import perform
    import resolve
    from platform_env import trial

    chooser = controller
    if v["tools"]["A"] == "actions":
        from rua_desk import point as chooser

    public, tr, judge = data
    replies, gates = deque(), deque()
    for turn in public["turns"]:
        step = turn["step"] + len(turn["holds"])
        gates.append(step)
        replies.append(turn["request"])
        sub = turn["outcome"]
        if "submitted" in sub:
            gates.append(step + len(sub["holds"]))
        replies.extend(sub["requests"])

    def complete(body, profile):
        q = replies.popleft()
        packet = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        assert (
            profile == v["profile"]
            and sha256(packet).hexdigest() == q["request_sha256"]
        )
        return {
            k: q[k]
            for k in (
                "text",
                "sent",
                "first",
                "end",
                "input_tokens",
                "output_tokens",
                "request_sha256",
            )
        }

    class Pool:
        def __init__(self, max_workers):
            assert max_workers == 1

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

        def submit(self, fn, *args):
            self.when = gates.popleft()
            self.answer = fn(*args)
            return self

        def done(self):
            return len(env.trace) >= self.when

        def result(self):
            assert len(env.trace) == self.when
            return self.answer

    class Waiting:
        done = ()

    def wait(*_args, **_kwargs):
        return Waiting

    pick = paired_control.decide
    with (
        TemporaryDirectory() as folder,
        trial(Path(folder), t) as env,
        ExitStack() as patches,
    ):
        for mod in (chooser, cycle, perform, paired_control):
            patches.enter_context(patch.object(mod, "ThreadPoolExecutor", Pool))
            patches.enter_context(patch.object(mod, "wait", wait))
        for mod in (commands, resolve, chooser):
            patches.enter_context(patch.object(mod, "complete", complete))
        patches.enter_context(
            patch.object(paired_control, "decide", lambda *a: pick(*a, infer=complete))
        )
        patches.enter_context(
            patch.object(
                decide,
                "HTTPConnection",
                side_effect=AssertionError("Network disabled during replay"),
            )
        )
        got = chooser.play(
            t["language"], v["profile"], env.state, env.photo, env.advance
        )
        assert not replies and not gates
        assert env.trace == tr["controls"] and env.photos == tr["frames"]
        assert env.privileged == judge["native_trace"]
        assert canonical(json.loads(json.dumps(got, allow_nan=False))) == canonical(
            public
        )


def panel_tag(split):
    if split.startswith("extra-"):
        return "fill" if split == "extra-00" else "extra"
    if split in ("dev", "transfer"):
        return split
    return {"mixed-00": "sample", "mixed-45": "distant"}.get(split, "remaining")


def pack(report, study, raw, source):
    out = report / ARCHIVE
    with lzma.open(out, "xt", encoding="utf8", preset=3) as stream:
        for name in study["batches"]:
            assert re.fullmatch("[a-z0-9-]+", name)
            m, records = raw_group(raw, name)
            assert restarts(raw / name) == study["restarts"].get(name, [])
            blob = json.dumps(
                [name, m, subjects(source, m["tasks"]), records],
                ensure_ascii=False,
                separators=(",", ":"),
                allow_nan=False,
            )
            assert "/home/" not in blob
            stream.write(blob + "\n")
    out.with_suffix(".xz.sha256").write_text(f"{fingerprint(out)}  {out.name}\n")


def validate_version(v, *, desk=False, extra=False):
    release = v["release"]
    assert release in checkpoint.PROFILES
    assert v["endpoint"] == checkpoint.spec(release) and v[
        "profile"
    ] == checkpoint.profile(release)
    assert (v["step_limit"], v["settle"], v["hz"]) == (HORIZON, 10, 20)
    if extra or desk:
        assert "scripts/rua_mix_runner.py" in v["sources"]
    if extra:
        assert "scripts/rua_extension.py" in v["sources"]
    if desk:
        for name in ("rua_desk/point", "rua_desk/experiment", "rua_palette/controls"):
            assert f"scripts/{name}.py" in v["sources"]
    assert v["tools"] == dict(B="sweep", R="metric", A="actions" if desk else "metric")
    assert v["views"] == dict(
        survey=1344 if desk else 448, close=1344, side=1280, wrist=448
    )
    for required in ("select_tool", "controller", "evaluate", "platform_env"):
        assert f"scripts/rua_unified/{required}.py" in v["sources"]
    for rel, h in v["sources"].items():
        assert (
            not Path(rel).is_absolute()
            and ".." not in Path(rel).parts
            and fingerprint(ROOT / rel) == h
        )


def summary(rows):
    out = {}
    for suite in sorted({r["suite"] for r in rows}):
        cases = [r for r in rows if r["suite"] == suite]
        assert len(cases) == len({(r["index"], r["state"]) for r in cases})
        results = {}
        for idx in sorted({r["index"] for r in cases}):
            batch = [r for r in cases if r["index"] == idx]
            assert all(r["language"] == batch[0]["language"] for r in batch)
            results[str(idx)] = dict(language=batch[0]["language"], **aggregate(batch))
        out[suite] = dict(total=aggregate(cases), by_task=results)
    return dict(total=aggregate(rows), by_suite=out)


def review(report, study, source=None, simulate=()):
    assert study["schema"] in ("rua-unified-1", "rua-desk-1", "rua-extension-1")
    extra = study["schema"] == "rua-extension-1"
    desk = study["schema"] == "rua-desk-1"
    names = study["batches"]
    assert names and len(names) == len(set(names)) and set(simulate) <= set(names)
    assert set(study["restarts"]) <= set(names)
    path = report / ARCHIVE
    assert (
        path.with_suffix(".xz.sha256").read_text()
        == f"{fingerprint(path)}  {path.name}\n"
    )
    reg = read(report / "protocol.json") if study["registered"] else None
    if reg:
        assert digest(reg) == study["registered"] and reg["when"].endswith("+00:00")
    if simulate:
        sys.path.insert(0, str(ROOT / "scripts/rua_unified"))
        if extra:
            from rua_extension import manifest
        elif desk:
            from rua_desk.experiment import manifest
        else:
            from evaluate import manifest
        import cv2

        cv2.setNumThreads(1)
    batches, versions, observations, panels = {}, {}, {}, {}
    with lzma.open(path, "rt", encoding="utf8") as stream:
        for name in names:
            tag, m, allowed, records = json.loads(stream.readline())
            assert tag == name and re.fullmatch("[a-z0-9-]+", name)
            check_restart(records, study["restarts"].get(name, []))
            v = m["version"]
            release, part = v["release"], m["split"]
            assert name == release + "-" + part
            assert part.startswith("extra-") == extra
            validate_version(v, desk=desk, extra=extra)
            assert versions.setdefault(release, v) == v
            identity = [
                v[k]
                for k in (
                    "sources",
                    "libero",
                    "versions",
                    "selection",
                    "tools",
                    "views",
                )
            ]
            assert versions.setdefault("common", identity) == identity
            assert [(t["suite"], t["index"], t["state"]) for t in m["tasks"]] == order(
                part
            )
            assert set(allowed) == {t["bddl_sha256"] for t in m["tasks"]}
            if source:
                assert allowed == subjects(source, m["tasks"])
            if part != "dev":
                assert extra or release + "-dev" in batches
                assert reg and reg["groups"][name] == digest(m)
            if name in simulate:
                assert m == manifest(release, part)
            rows = []
            for i, (t, record) in enumerate(zip(m["tasks"], records, strict=True)):
                try:
                    r = score(t, record, allowed[t["bddl_sha256"]], desk=desk)
                    rows.append(r)
                    key = t["suite"], t["index"], t["state"]
                    p, tr, j = record
                    first = p["turns"][0]
                    state = (
                        t,
                        tr["frames"][0],
                        first["picture"],
                        j["native_trace"][:11],
                    )
                    assert state == observations.setdefault(key, state)
                    h = first["request"]["request_sha256"]
                    assert h == observations.setdefault((*key, v["profile"]), h)
                    if name in simulate:
                        replay(t, record, v)
                except Exception as exc:
                    raise RuntimeError(f"Problem in {name}/{i:03}") from exc
            batches[name] = dict(summary=aggregate(rows), rows=rows)
            panels.setdefault(release + "-" + panel_tag(part), []).extend(rows)
            if part.startswith("mixed-"):
                panels.setdefault(release + "-mixed", []).extend(rows)
            print(
                name,
                {
                    k: batches[name]["summary"][k]
                    for k in (
                        "n",
                        "native",
                        "complete",
                        "revised",
                        "recovered",
                        "wrong_motion",
                        "false_confirmation",
                    )
                },
                flush=True,
            )
        assert not stream.read(1)
    return dict(
        study=digest(study),
        batches=batches,
        groups={tag: summary(rows) for tag, rows in panels.items()},
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--libero-source", type=Path)
    ap.add_argument("--pack-root", type=Path)
    ap.add_argument("--simulate", nargs="*")
    a = ap.parse_args()
    study = read(a.report / "study.json")
    if a.pack_root:
        if not a.libero_source:
            ap.error("Specify --libero-source")
        pack(a.report, study, a.pack_root, a.libero_source)
    result = review(
        a.report,
        study,
        a.libero_source,
        study["batches"] if a.simulate == [] else a.simulate or (),
    )
    path = a.report / "summary.json"
    if a.pack_root:
        with path.open("x") as out:
            json.dump(
                result, out, ensure_ascii=False, separators=(",", ":"), allow_nan=False
            )
            out.write("\n")
    assert result == read(path)
    print("Verified mixed tool selection, pre-action revisions, and terminal outcomes.")


if __name__ == "__main__":
    main()
