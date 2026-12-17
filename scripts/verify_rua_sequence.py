"""Independent order, placement and interruption checks for two-grasp experiments."""

import argparse
from collections import Counter, deque
from hashlib import sha256
import json
import lzma
import math
from pathlib import Path
import re
import sys

from rua_revision import checkpoint
from rua_runs import restarts
from verify_rua_stream import (
    ROOT,
    NS,
    check_restart,
    digest,
    fingerprint,
    ms,
    read,
    stats,
)

if not __debug__:
    raise RuntimeError("Do not disable audit assertions")

REPORT = ROOT / "docs/agent-rua/sequence"
ARCHIVE = "observations.jsonl.xz"
LIMIT = 0.012
LO = (-0.31, -0.238, 0.019, -math.pi / 6, -math.pi / 6, -math.pi / 2, 0.007)
HI = (0.31, 0.238, 0.23, math.pi / 6, math.pi / 6, math.pi / 2, 0.054)
SPEED = (0.014, 0.014, 0.010, 0.09, 0.09, 0.09, 0.009)
HOME = (0, -0.212, 0.155, 0, 0, 0, 0.052)


def check_timing(c, r, v):
    """Validate ordering at the output boundary and derive fixture ticks independently."""
    rows = r["ticks"]
    start = v["start"]
    assert (v["hz"], start, v["horizon"], v["age_ns"]) == (20, 14, 395, 1_800_000_000)
    assert start < len(rows) <= v["horizon"]
    edit = push = None
    approach = transit = 0
    signals = {start: c["instruction"]}
    impulses = []
    for i, t in enumerate(rows):
        if c["update"] and approach == c["edit_after"] and edit is None:
            edit = i
            signals[i] = c["update"]
        if t["stage"] == 1:
            approach += t["phase"] == "approach"
            if t["phase"] == "carry":
                if transit == c["push_after"] and c["force"]:
                    push = i
                transit += 1
        f = (
            c["cue"]
            if i in (2, 3)
            else c["force"]
            if push is not None and i in (push, push + 1)
            else None
        )
        if f:
            x, y = f
            impulses.append([i, [x, y, 0, 0.018 * y, -0.018 * x, 0]])
        assert i == t["tick"] and t["due"] == rows[0]["due"] + i * NS
        assert t["due"] <= t["captured"] <= t["issued"] <= t["done"]
        assert t["epoch"] == len([k for k in signals if k <= i])
        assert t["stage"] in (0, 1) and (not i or rows[i - 1]["stage"] <= t["stage"])
        prev = rows[i - 1]["command"] if i else HOME
        since = rows[i - 1]["done"] if i else t["due"]
        assert since <= t["captured"]
        if i in signals:
            assert max(t["due"], since) <= t["arrival"] <= t["captured"]
        else:
            assert t["arrival"] is None
        assert len(t["poses"]) == len(c["layout"]["pieces"])
        for vector in [t["actual"], t["command"], *t["poses"]]:
            assert len(vector) == 7 and all(math.isfinite(x) for x in vector)
        for val, lo, hi, old, rate in zip(
            t["command"], LO, HI, prev, SPEED, strict=True
        ):
            assert lo <= val <= hi
            if t["phase"] != "hold":
                assert abs(val - old) <= rate + 1e-10
        if i == edit:
            assert t["phase"] == "hold"
            assert t["command"] == [
                min(hi, max(lo, x))
                for x, lo, hi in zip(t["actual"], LO, HI, strict=True)
            ]
    assert impulses == r["impulses"] and edit == r["edit"]
    log = r["events"]
    assert [e["at"] for e in log] == sorted(e["at"] for e in log)
    assert [(e["tick"], e["text"]) for e in log if e["event"] == "language"] == list(
        signals.items()
    )
    for e in log:
        t = rows[e["tick"]]
        assert t["captured"] <= e["at"] <= t["issued"]
        assert t["epoch"] == e["epoch"]
        if e["event"] == "track":
            assert v["mode"] in ("live", "patch") and e["stage"] == 1
            if not e["waiting"]:
                assert e["drift"] > 0.008 and len(e["samples"]) == 3
                assert all(math.dist(p, e["samples"][-1]) < 0.003 for p in e["samples"])
    end = [e for e in log if e["event"] == "end"]
    if end:
        assert end == [log[-1]] and log[-1]["status"] == r["status"]
        assert len(rows) == min(log[-1]["tick"] + 8, v["horizon"])
        assert all(t["phase"] == "hold" for t in rows[log[-1]["tick"] :])
    else:
        assert len(rows) == v["horizon"] and r["status"] == "timeout"
    submits = [e for e in log if e["event"] == "submit"]
    arrivals = [e for e in log if e["event"] == "ready"]
    assert len(arrivals) <= len(submits) == len(r["requests"]) <= 2
    for i, (s, q) in enumerate(zip(submits, r["requests"], strict=True)):
        assert s["epoch"] == i + 1 and q["tick"] == s["tick"]
        assert q["reference"] == s["reference"]
        assert q["words"] == list(signals.values())[: i + 1]
        assert q["history"] == (0 if i == 0 and v["mode"] != "last" else None)
        assert s["at"] <= q["sent"] <= q["first"] <= q["end"]
        assert 0 < q["output_tokens"] <= 22 and q["input_tokens"] > 0
        assert re.fullmatch("[0-9a-f]{64}", q["request_sha256"])
        if i < len(arrivals):
            a = arrivals[i]
            assert a["source_tick"] == s["tick"] and a["epoch"] == s["epoch"]
            assert q["end"] <= a["at"]
            if a["at"] - rows[q["tick"]]["captured"] > v["age_ns"]:
                assert r["status"] == "stale" and a["tick"] == log[-1]["tick"]
    if v["mode"] == "patch":
        assert c["family"] in ("revise", "joint")
        swaps = [e for e in log if e["event"] == "replacement"]
        releases = [e for e in log if e["event"] == "dispatch" and e["epoch"] == 2]
        assert len(releases) <= len(swaps) <= 1
        if len(submits) == 2:
            first, second = r["requests"]
            held = first["text"].split(",")[1][1:]
            assert second["held"] == submits[1]["held"] == held
            assert re.fullmatch(r"[UDLR][0-9]{3}", held)
            assert second["reference"] not in second["keys"]
            assert second["text"] == "X" or second["text"] in second["keys"]
            assert 0 < second["output_tokens"] <= 6
            if swaps:
                e = swaps[0]
                assert e["epoch"] == 2 and held == e["held"]
                assert e["observed"]["role"] == "graspable"
                assert second["text"] != "X"
                if releases:
                    event = releases[0]
                    assert (
                        event["at"] >= e["at"]
                        and e["observed"]["color_hint"] == e["required"]
                    )
                    term = event["binding"]["term"]
                    assert (
                        term["source"]
                        == event["binding"]["request"]["object_id"]
                        == e["observed"]["ref"]
                    )
                    assert held == f"{term['direction']}{term['amount']:03d}"
        else:
            assert not swaps
    return edit, push


def error(origin, target, shift_mm):
    return math.dist(
        target[:2], [x + d / 1000 for x, d in zip(origin[:2], shift_mm, strict=True)]
    )


def rested(pose, item):
    return (
        abs(pose[2] - item["half"][2]) <= 0.004
        and 1 - 2 * (pose[4] ** 2 + pose[5] ** 2) >= 0.985
    )


def moved(rows, origin, piece):
    return any(
        math.dist(t["poses"][piece][:3], origin[piece][:3]) > LIMIT for t in rows
    )


def lifted(rows, index, origin):
    return any(
        t["phase"] in ("lift", "carry", "lower", "wait_reference")
        and t["poses"][index][2] - origin[index][2] > 0.075
        for t in rows
    )


def physical(c, rows, first_tick, start=14):
    """Use only physical states and the reference instruction. No detector or model labels."""
    pieces = c["layout"]["pieces"]
    first, second = c["first"], c["second"]
    cancel = c["family"] == "cancel"
    active = rows[start:]
    base = rows[start]["poses"]
    before = rows[start : first_tick + 1] if first_tick is not None else active
    after = rows[first_tick:] if first_tick is not None else []
    target = rows[first_tick]["poses"][first] if first_tick is not None else None
    first_error = (
        error(base[first], target, c["desired_mm"]) if target is not None else None
    )
    raised = lifted(before, first, base)
    premature = any(moved(before, base, i) for i in range(len(pieces)) if i != first)
    first_ok = bool(
        raised
        and not premature
        and target is not None
        and first_error <= LIMIT
        and rested(target, pieces[first])
        and rows[first_tick]["actual"][-1] >= 0.045
    )
    disturbed = any(
        moved(active, base, i)
        for i in range(len(pieces))
        if i != first and (cancel or i != second)
    )
    if target is not None and not c["force"]:
        disturbed |= moved(after, rows[first_tick]["poses"], first)
    second_lift = lifted(after, second, base)
    last = rows[-6:]
    final_error = max(
        error(t["poses"][first], t["poses"][second], c["relation_mm"]) for t in last
    )
    steady = all(
        t["actual"][-1] >= 0.045
        and all(rested(t["poses"][i], p) for i, p in enumerate(pieces))
        for t in last
    )
    close = any(t["phase"] == "close" for t in after)
    complete = (
        first_ok
        and not disturbed
        and steady
        and (
            not close and not second_lift
            if cancel
            else close and second_lift and final_error <= LIMIT
        )
    )
    return dict(
        first_lift=raised,
        second_lift=second_lift,
        first_ok=first_ok,
        premature=premature,
        disturbed=disturbed,
        physical=complete,
        second_close=close,
        first_error_mm=round(first_error * 1000, 3)
        if first_error is not None
        else None,
        final_error_mm=round(final_error * 1000, 3)
        if not cancel and second_lift
        else None,
    )


def score(c, r, v):
    edit, push = check_timing(c, r, v)
    rows = r["ticks"]
    log = r["events"]
    observed = [e for e in log if e["event"] == "observed"]
    first_tick = observed[0]["tick"] if observed else None
    d = physical(c, rows, first_tick)
    cancel = c["family"] == "cancel"
    if observed:
        assert [e["stage"] for e in observed] == list(range(len(observed)))
    if r["status"] == "verified":
        assert len(observed) == 2 and all(e["visible"] for e in observed)
    missing = (bool(c["update"]) and edit is None) or (
        bool(c["force"]) and (push is None or push + 1 >= len(rows))
    )
    obsolete = 0
    hold_ms = change_ms = None
    if edit is not None:
        t = rows[edit]
        hold_ms = ms(t["issued"] - t["arrival"])
        release = [e for e in log if e["event"] == "dispatch" and e["epoch"] == 2]
        ready = [e for e in log if e["event"] == "ready" and e["epoch"] == 2]
        if cancel:
            assert not release and not ready
        if release:
            assert ready and release[0]["at"] >= ready[0]["at"]
            change_ms = ms(release[0]["at"] - t["arrival"])
        until = release[0]["tick"] if release else len(rows)
        obsolete = sum(
            row["phase"] not in (("hold",) if cancel else ("hold", "rescan"))
            for row in rows[edit:until]
        )
    corrections = [e for e in log if e["event"] == "track" and not e["waiting"]]
    correction_ms = None
    if push is not None and corrections:
        later = [e for e in corrections if e["tick"] > push]
        if later:
            correction_ms = ms(later[0]["at"] - rows[push]["issued"])
    claim = r["status"] == ("operator_stop" if cancel else "verified")
    valid = d["physical"] and not missing and not obsolete
    return dict(
        name=c["name"],
        family=c["family"],
        status=r["status"],
        reason=log[-1].get("reason"),
        success=bool(claim and valid),
        false_confirmation=r["status"] == "verified" and (cancel or not valid),
        missing_event=missing,
        old_commands=obsolete,
        corrections=len(corrections),
        correction_ms=correction_ms,
        hold_ms=hold_ms,
        redispatch_ms=change_ms,
        elapsed_ms=ms(rows[-1]["done"] - rows[0]["due"]),
        requests=len(r["requests"]),
        generation_ms=[ms(q["end"] - q["sent"]) for q in r["requests"]],
        missed=sum(t["done"] > t["due"] + NS for t in rows),
        ticks=len(rows),
        **d,
    )


def aggregate(rows):
    families = {}
    for key in sorted({r["family"] for r in rows}):
        sub = [r for r in rows if r["family"] == key]
        families[key] = [sum(r["success"] for r in sub), len(sub)]
    counts = {
        k: sum(r[k] for r in rows)
        for k in (
            "first_lift",
            "first_ok",
            "second_lift",
            "success",
            "physical",
            "false_confirmation",
            "premature",
            "disturbed",
            "missing_event",
            "old_commands",
            "corrections",
            "requests",
            "ticks",
            "missed",
        )
    }
    timing = {
        k: stats(r[k] for r in rows)
        for k in (
            "hold_ms",
            "redispatch_ms",
            "correction_ms",
            "first_error_mm",
            "final_error_mm",
            "elapsed_ms",
        )
    }
    return dict(
        n=len(rows),
        families=families,
        **counts,
        **timing,
        generation_ms=stats(x for r in rows for x in r["generation_ms"]),
        statuses=dict(Counter(r["status"] for r in rows)),
    )


class Mailbox:
    """Reissue actual observed prompts and release archived replies at the polled tick."""

    def __init__(self, r):
        self.responses = deque(r["requests"])
        self.completions = deque(
            e["tick"] for e in r["events"] if e["event"] == "ready"
        )
        self.tick = -1

    def submit(self, _, view, prior, words, profile, ref, *extra):
        if extra:
            from rua_remaining import packet
        else:
            from program import packet

        body, fields = packet(view, prior, words, profile, ref, *extra)
        q = self.responses.popleft()
        assert fields == {k: q[k] for k in fields}
        raw = json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode()
        assert sha256(raw).hexdigest() == q["request_sha256"]
        ready = self.completions.popleft() if self.completions else None

        class Reply:
            def done(inner):
                return ready == self.tick

            def result(inner):
                return q

        return Reply()

    def shutdown(self, wait):
        assert wait and not self.responses and not self.completions


def replay(c, r, v):
    from executor import Executor
    from stimulus import Fixture, START
    from world import Layout, World
    from observe import measure

    inbox = Mailbox(r)
    clock = deque(e["at"] for e in r["events"])
    if v["mode"] == "patch":
        from rua_remaining import Preserve as factory
    else:
        factory = Executor
    agent = factory(v["profile"], v["mode"], mailbox=inbox, clock=clock.popleft)
    events = Fixture(c)
    with World(Layout.parse(c["layout"])) as w:
        w.view("wrist")
        measure(0, 0, w.view())
        for t in r["ticks"]:
            tick = inbox.tick = t["tick"]
            assert (
                w.clock == tick
                and w.read().tolist() == t["actual"]
                and w.truth().tolist() == t["poses"]
            )
            message = c["instruction"] if tick == START else events.edit(tick)
            shot = measure(tick, t["captured"], w.view())
            assert shot.fingerprint == t["shot"]
            command, phase = agent.tick(
                shot, w.read(), lambda: w.view("wrist"), message
            )
            assert (agent.index, agent.epoch, phase) == (
                t["stage"],
                t["epoch"],
                t["phase"],
            )
            assert command.tolist() == t["command"]
            events.act(w, agent.index, phase)
            w.step(command)
    requests, log = agent.close()
    assert requests == r["requests"] and json.loads(json.dumps(log)) == r["events"]
    assert not clock and (agent.terminal or "timeout") == r["status"]
    assert events.impulses == r["impulses"] and events.message == r["edit"]


def group(folder):
    m = read(folder / "manifest.json")
    return m, [read(folder / f"{i:03}" / "record.json") for i in range(len(m["cases"]))]


def pack(root, out, plan):
    path = out / ARCHIVE
    with lzma.open(path, "xt", preset=4, encoding="utf8") as f:
        for name in plan["batches"]:
            assert re.fullmatch("[a-z0-9-]+", name)
            m, r = group(root / name)
            assert plan["restarts"].get(name, []) == restarts(root / name)
            for rel, h in m["version"]["sources"].items():
                assert ".." not in Path(rel).parts and not Path(rel).is_absolute()
                p = (
                    root / (name + "-src") / Path(rel).name
                    if rel.startswith("scripts/rua_sequence/")
                    else ROOT / rel
                )
                assert fingerprint(p) == h
            f.write(
                json.dumps(
                    [name, m, r],
                    ensure_ascii=False,
                    allow_nan=False,
                    separators=(",", ":"),
                )
                + "\n"
            )
    path.with_suffix(".xz.sha256").write_text(f"{fingerprint(path)}  {ARCHIVE}\n")


def review(root, plan, simulate=None):
    if simulate is not None:
        assert set(simulate) <= set(plan["current"])
        sys.path[:0] = [
            str(ROOT / f)
            for f in (
                "src",
                "scripts/rua_sequence",
                "scripts/rua_stream",
                "scripts/rua_transfer",
                "scripts/rua_console",
            )
        ]
        from experiment import manifest
        import cv2

        cv2.setNumThreads(1)
    path = root / ARCHIVE
    assert path.with_suffix(".xz.sha256").read_text().split()[0] == fingerprint(path)
    results, versions, stimuli, inputs, variants = {}, {}, {}, {}, {}
    with lzma.open(path, "rt", encoding="utf8") as f:
        for name in plan["batches"]:
            line = f.readline(128 << 20)
            assert line.endswith("\n")
            batch, m, records = json.loads(line)
            assert batch == name and name not in results
            check_restart(records, plan["restarts"].get(name, []))
            v = versions[name] = m["version"]
            model, mode, split = v["release"], v["mode"], m["split"]
            assert mode in ("last", "bound", "live", "patch") and v[
                "profile"
            ] == checkpoint.profile(model)
            assert v["server"] == checkpoint.spec(model)
            active = name in plan["current"]
            selected = (
                active and simulate is not None and (not simulate or name in simulate)
            )
            if active:
                for rel, h in v["sources"].items():
                    assert (
                        not Path(rel).is_absolute()
                        and ".." not in Path(rel).parts
                        and fingerprint(ROOT / rel) == h
                    )
                additions = {
                    "scripts/rua_remaining.py",
                    "scripts/rua_edit.py",
                    "scripts/rua_dynamics/appearance.py",
                }
                patch = mode == "patch"
                assert set(v["sources"]) & additions == (additions if patch else set())
                common = {k: h for k, h in v["sources"].items() if k not in additions}
                assert [common, v["packages"]] == stimuli.setdefault(
                    (split, "shared"), [common, v["packages"]]
                )
                assert m["cases"] == stimuli.setdefault((split, patch), m["cases"])
                assert (
                    len(m["cases"])
                    == ({"new": 12, "dev": 2} if patch else {"new": 36, "dev": 6})[
                        split
                    ]
                )
                if split == "new":
                    file, lock = plan["registered"][name]
                    assert (
                        file
                        == "protocol-"
                        + ("patch-" if patch else "")
                        + ("fast" if model == "fast" else "base")
                        + ".json"
                    )
                    reg = read(root / file)
                    assert (
                        digest(reg) == lock
                        and digest(m) == reg["groups"][model + "-" + mode]
                    )
                key = (model, split, mode)
                assert key not in variants
                variants[key] = name
                if selected:
                    if patch:
                        from rua_remaining import manifest as edited

                        assert m == edited(model, split)
                    else:
                        assert m == manifest(model, mode, split)
            rows = []
            for i, (c, r) in enumerate(zip(m["cases"], records, strict=True)):
                try:
                    rows.append(score(c, r, v))
                    if active:
                        i = c["name"]
                        q = r["requests"][0]
                        for k, h in (
                            (("frame", split, i), q["image_sha256"]),
                            (
                                ("request", split, i, v["profile"], mode == "last"),
                                q["request_sha256"],
                            ),
                            (
                                ("layout", split, i),
                                digest([t["poses"] for t in r["ticks"][:15]]),
                            ),
                        ):
                            assert h == inputs.setdefault(k, h)
                    if selected:
                        replay(c, r, v)
                except Exception as exc:
                    raise RuntimeError(f"Evidence error {name} at {i}") from exc
            results[name] = dict(rows=rows, summary=aggregate(rows))
            print(name, results[name]["summary"]["families"], flush=True)
        assert not f.read(1)
    assert set(plan["current"]) == set(variants.values())
    assert set(plan["registered"]) == {
        n for (_, split, _), n in variants.items() if split == "new"
    }
    assert set(map(tuple, plan["frozen"])) == {
        (variants[release, "dev", mode], n)
        for (release, split, mode), n in variants.items()
        if split == "new"
    }
    for first, second in plan["frozen"]:
        assert versions[first] == versions[second]
    paired = {}
    for release, split, mode in variants:
        if mode == "patch":
            assert stimuli[split, True] == [
                c for c in stimuli[split, False] if c["family"] in ("revise", "joint")
            ]
            left = [
                r
                for r in results[variants[release, split, "live"]]["rows"]
                if r["family"] in ("revise", "joint")
            ]
            right = results[variants[release, split, "patch"]]["rows"]
            assert [r["name"] for r in left] == [r["name"] for r in right]
            paired[f"{release}-{split}-live-patch"] = dict(
                Counter(
                    f"{int(s['success'])}{int(t['success'])}"
                    for s, t in zip(left, right, strict=True)
                )
            )
        if mode != "live":
            continue
        for a, b in (("last", "bound"), ("bound", "live")):
            left = results[variants[release, split, a]]["rows"]
            right = results[variants[release, split, b]]["rows"]
            pairs = Counter(
                f"{int(s['success'])}{int(t['success'])}"
                for s, t in zip(left, right, strict=True)
            )
            paired[f"{release}-{split}-{a}-{b}"] = dict(pairs)
    return dict(study=digest(plan), batches=results, paired=paired)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--pack-root", type=Path)
    ap.add_argument("--simulate", nargs="*", metavar="BATCH")
    a = ap.parse_args()
    study = read(a.report / "study.json")
    if a.pack_root:
        pack(a.pack_root, a.report, study)
    value = review(a.report, study, a.simulate)
    path = a.report / "summary.json"
    if a.pack_root:
        with path.open("x", encoding="utf8") as f:
            json.dump(value, f, indent=2, ensure_ascii=False, allow_nan=False)
            f.write("\n")
    assert value == read(path)
    print("Verified paired inputs, ordered transfers and final positions.")


if __name__ == "__main__":
    main()
