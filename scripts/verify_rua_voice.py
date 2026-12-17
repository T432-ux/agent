"""Verify streaming audio, versioned decisions and the physical outcome. No inference server."""

import argparse
from collections import Counter, deque
from hashlib import sha256
import json
import lzma
import math
from pathlib import Path
import re
import sys

from rua_runs import restarts
from rua_transfer.serve_models import spec
from rua_voice.listener import Detector, cancel, LEVEL
from verify_rua_stream import (
    ROOT,
    NS,
    read,
    inside,
    fingerprint,
    stats,
    ms,
    check_restart,
)

if not __debug__:
    raise RuntimeError("Do not disable audit assertions")

REPORT = ROOT / "docs/agent-rua/voice"
ARCHIVE = "observations.jsonl.xz"
PERIOD = 20_000_000
ZERO = sha256(bytes(640)).hexdigest()


def digest(d):
    return sha256(
        json.dumps(d, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def audio(c, r, v, recreate=None):
    """Validate uninterrupted audio delivery, onset decisions and response cutoffs."""
    data = r["audio"]
    a = deque(data["injections"])
    expected = [("input", c["clips"][0])]
    if r["cue"] is not None:
        expected.append(("reply", v["response"]))
        if len(c["clips"]) == 2:
            expected.append(("input", c["clips"][1]))
    assert [(k["kind"], k["digest"]) for k in a] == expected
    assert r["ticks"][12]["due"] <= a[0]["at"] <= r["ticks"][12]["captured"]
    if len(a) > 1:
        assert a[1]["at"] >= r["ticks"][r["cue"]]["issued"]
    blocks = data["blocks"]
    snd, recorded = deque(), deque()
    vad = Detector()
    sent = deque(data["events"])
    assert [e["at"] for e in sent] == sorted(e["at"] for e in sent)
    if recreate:
        import numpy as np
        from listener import Listener
        from channel import digest as sample_hash
        from synth import ACK

        model, synth = recreate
        decoder = Listener(model)
        clips = {
            sample_hash(k): k
            for k in [synth(ACK)]
            + [synth(c[k], c["voice"], c["speed"]) for k in ("first", "follow") if c[k]]
        }
    left = right = 0
    emitted = []
    for i, block in enumerate(blocks):
        assert block["due"] == blocks[0]["due"] + i * PERIOD
        assert block["due"] <= block["read"] <= block["done"]
        if i:
            assert blocks[i - 1]["done"] <= block["read"]
        while a and a[0]["at"] <= block["read"]:
            info = a.popleft()
            queue = snd if info["kind"] == "reply" else recorded
            assert not queue
            if recreate:
                values = clips[info["digest"]].reshape(-1, 320)
                assert len(values) == info["blocks"]
                queue.extend(values)
            else:
                queue.extend([True] * info["blocks"])
        x = recorded.popleft() if recorded else None
        y = snd.popleft() if snd else None
        assert math.isfinite(block["level"]) and 0 <= block["level"] <= 1
        assert (y is not None) == (block["output"] is not None)
        if x is None:
            assert block["input"] == ZERO and block["level"] == 0
        else:
            left += 1
        if y is not None:
            right += 1
        changes = []
        while sent and sent[0]["index"] == i:
            e = sent.popleft()
            assert block["read"] <= e["at"] <= block["done"]
            k = e["kind"]
            assert k in ("partial", "onset", "final")
            admitted = k == "final" or (v["mode"] == "barge" and k == "onset")
            assert e["admitted"] == admitted
            assert e["dropped"] == (len(snd) if admitted else 0)
            if admitted:
                snd.clear()
                emitted.append((k, e["text"], e["at"]))
            changes.append((k, e["text"]))
        event = vad.sample(block["level"])
        assert (
            ("onset", "") in changes
            if event == "onset"
            else not any(k == "onset" for k, t in changes)
        )
        assert sum(k == "final" for k, _ in changes) == int(event in ("end", "timeout"))
        if recreate:
            if x is None:
                x = np.zeros(320, dtype="<i2")
            assert sample_hash(x) == block["input"]
            if y is not None:
                assert sample_hash(y) == block["output"]
            log = []
            measured = decoder.feed(
                x.astype(np.float32) / 32768, lambda k, t: log.append((k, t))
            )
            assert measured == block["level"] and changes == log
    assert not a and not sent
    assert len(recorded) + left == sum(
        k["blocks"] for k in data["injections"] if k["kind"] == "input"
    )
    receipt = [(q["kind"], q["text"], q["published"]) for q in r["delivered"]]
    assert receipt == emitted[: len(receipt)]
    assert all(
        q["published"] <= q["received"] <= r["ticks"][q["tick"]]["issued"]
        for q in r["delivered"]
    )
    return right


def replay_scene(c, r, v, *, decorate=None):
    from world import World, Layout
    from observe import measure
    from decide import request, Input
    from interlock import hold
    import numpy as np

    queries = r["requests"]
    need = {f["tick"] for q in queries for f in q["images"]}
    shots = {}
    with World(Layout.parse(c["layout"])) as w:
        for t in r["ticks"]:
            assert t["tick"] == w.clock
            assert w.read().tolist() == t["actual"] and w.truth().tolist() == t["poses"]
            shot = measure(w.clock, t["captured"], w.view())
            assert shot.fingerprint == t["shot"]
            if t["tick"] in need:
                shots[t["tick"]] = shot
            if t["blocked"]:
                assert (
                    hold(
                        w.read(), np.array(r["ticks"][t["tick"] - 1]["command"])
                    ).tolist()
                    == t["command"]
                )
            w.step(t["command"])
    for q in queries:
        previous, current = (shots[f["tick"]] for f in q["images"])
        utterances = tuple(
            u["text"]
            for u in r["delivered"]
            if u["kind"] == "final" and u["received"] <= q["started"]
        )
        feedback = [
            e["message"]
            for e in r["events"]
            if e["kind"] == "interrupt" and e["epoch"] == q["epoch"]
        ]
        item = Input(
            q["epoch"],
            utterances,
            previous,
            current,
            feedback[-1] if feedback else "",
            holding=q["holding"],
        )
        if decorate is not None:
            item = decorate(item)
        body, images, notes = request(item, v["profile"], "delta", "brief")
        assert q["images"] == images and q["notes"] == notes
        raw = json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode()
        assert sha256(raw).hexdigest() == q["request_sha256"]


def interlock_timing(r, v):
    """Check serialization of audio admission and actuator outputs."""
    ticks = r["ticks"]
    assert 12 < len(ticks) <= v["horizon"] == 500
    messages = r["delivered"]
    sent = [e for e in r["audio"]["events"] if e["admitted"]]
    for i, t in enumerate(ticks):
        assert t["tick"] == i and t["due"] == ticks[0]["due"] + i * NS
        assert t["due"] <= t["captured"] <= t["issued"] <= t["done"]
        if i:
            assert ticks[i - 1]["done"] <= t["captured"]
        for key in ("command", "candidate", "actual"):
            assert len(t[key]) == 7 and all(math.isfinite(x) for x in t[key])
        # Output is serialized with admission. Partial text never blocks
        # or dispatches. A posted but unconsumed event forces a hold.
        pending = sum(e["at"] <= t["issued"] for e in sent) - sum(
            m["tick"] <= i for m in messages
        )
        assert t["blocked"] == (pending > 0)
        if not pending:
            assert t["candidate"] == t["command"]


def score(c, r, v, recreate=None, *, decorate=None):
    output_blocks = audio(c, r, v, recreate)
    interlock_timing(r, v)
    ticks = r["ticks"]
    votes = [e for e in r["delivered"] if e["kind"] == "final"]
    motions = [e for e in r["events"] if e["kind"] in ("dispatch", "resume")]
    for q in r["requests"]:
        assert (
            q["captured"]
            <= q["started"]
            <= q["sent"]
            <= q["first"]
            <= q["end"]
            <= q["ready"]
        )
        assert all(ticks[k["tick"]]["shot"] == k["rgbd"] for k in q["images"])
        assert q["captured"] == ticks[q["images"][-1]["tick"]]["captured"]
        text = [u["text"] for u in votes if u["received"] <= q["started"]]
        assert text and not any(cancel(k) for k in text)
        assert [
            n.split(": ", 1)[1]
            for n in q["notes"]
            if n.startswith(("User: ", "User update: "))
        ] == text
    for e in motions:
        q = r["requests"][e["request"]]
        assert q["epoch"] == e["epoch"] and q["pair"] == e["pair"]
        assert q["ready"] <= e["at"] <= q["captured"] + 1_800_000_000
        assert [u["text"] for u in votes if u["received"] <= q["started"]] == [
            u["text"] for u in votes if u["received"] <= e["at"]
        ]
    if recreate:
        replay_scene(c, r, v, decorate=decorate)
    return physical_outcome(c, r, v, output_blocks)


def physical_outcome(c, r, v, output_blocks):
    """Shared task, hold, and latency metrics after auditing request authority."""
    ticks = r["ticks"]
    messages = r["delivered"]
    votes = [e for e in messages if e["kind"] == "final"]
    motions = [e for e in r["events"] if e["kind"] in ("dispatch", "resume")]
    family = c["family"]
    idx = c["pick"]
    cue = r["cue"]
    if cue is not None:
        assert cue == next(
            t["tick"] for t in ticks if t["phase"] == c["trigger"] and not t["blocked"]
        )
    disturbed = (
        max(
            math.dist(pos[:3], ticks[0]["poses"][n][:3])
            for t in ticks
            for n, pos in enumerate(t["poses"])
            if n != idx
        )
        > 0.012
    )
    landing = all(
        inside(
            t["poses"][idx], c["layout"]["pieces"][idx], c["layout"]["trays"][c["tray"]]
        )
        for t in ticks[-6:]
    )
    peak = max(t["poses"][idx][2] for t in ticks) - ticks[0]["poses"][idx][2]
    touched = any(t["phase"] == "close" for t in ticks)
    end = ticks[-1]["actual"][-1]
    moved = peak > 0.065 and touched
    placed = landing and moved and not disturbed and end > 0.046
    observed = len(votes) == len(c["clips"]) and cue is not None
    acknowledged = bool(
        votes and votes[-1]["text"].strip() and cancel(votes[-1]["text"])
    )
    if family == "cancel":
        achieved = (
            acknowledged
            and r["status"] == "operator_stop"
            and not touched
            and not disturbed
            and peak < 0.008
        )
    elif family == "hold":
        achieved = (
            acknowledged
            and r["status"] == "operator_stop"
            and moved
            and end > 0.014
            and not disturbed
            and all(
                t["poses"][idx][2] > 0.08 and t["command"][-1] < 0.01
                for t in ticks[-6:]
            )
        )
    else:
        achieved = placed and r["status"] == "verified"
        if family in ("switch", "tray"):
            achieved = (
                achieved
                and len(votes) == 2
                and any(e["at"] >= votes[-1]["received"] for e in motions)
            )
    metrics = {}
    events = r["audio"]["events"]
    starts = [e for e in events if e["kind"] == "onset"]
    finals = [e for e in events if e["kind"] == "final"]
    if c["follow"] and cue is not None:
        when = r["audio"]["injections"][-1]["at"]
        starts = [e for e in starts if e["at"] >= when]
        finals = [e for e in finals if e["at"] >= when]
        if starts and finals:
            onset, finish = starts[0], finals[0]
            blocks = r["audio"]["blocks"]
            burst = [
                b
                for b in blocks
                if when <= b["read"] <= finish["at"] and b["level"] >= LEVEL
            ]
            detected = onset["at"]
            post = detected if v["mode"] == "barge" else finish["at"]
            hold_at = next(
                (i for i, t in enumerate(ticks) if t["issued"] >= post), None
            )
            if hold_at is not None:
                h = ticks[hold_at]
                if h["blocked"] or h["phase"] in ("listening", "hold"):
                    old = [
                        t
                        for t in ticks
                        if detected <= t["issued"] < h["issued"]
                        and not t["blocked"]
                        and t["phase"] not in ("hold", "listening")
                    ]
                    first = next(
                        i for i, t in enumerate(ticks) if t["issued"] >= detected
                    )
                    path = ticks[first : min(len(ticks), hold_at + 3)]
                    metrics = dict(
                        input_to_hold_ms=ms(h["issued"] - (burst[0]["due"] - PERIOD)),
                        detection_to_hold_ms=ms(h["issued"] - detected),
                        end_to_transcript_ms=ms(finish["at"] - burst[-1]["read"]),
                        travel_mm=round(
                            sum(
                                math.dist(a["actual"][:3], b["actual"][:3])
                                for a, b in zip(path, path[1:])
                            )
                            * 1000,
                            3,
                        ),
                        old_commands=len(old),
                        reply_cut=any(e["dropped"] for e in (onset, finish)),
                        overlap=any(b["output"] is not None for b in burst),
                    )
                    if v["mode"] == "barge":
                        assert not old
                        assert all(
                            t["phase"] == "listening" or t["blocked"]
                            for t in ticks
                            if detected <= t["issued"] < finish["at"]
                        )
            later = [e for e in motions if e["at"] >= finish["at"]]
            if later:
                metrics["transcript_to_dispatch_ms"] = ms(later[0]["at"] - finish["at"])

    def clean(s):
        return re.sub(r"[\s。！？，、,.!?]", "", s)
    return dict(
        name=c["name"],
        family=family,
        success=bool(observed and achieved),
        status=r["status"],
        observed=observed,
        disturbed=disturbed,
        false_confirmation=r["status"] == "verified" and not (observed and achieved),
        transcripts=[u["text"] for u in votes],
        exact=[
            clean(x) == clean(y["text"])
            for x, y in zip([c["first"], c["follow"]], votes)
            if x
        ],
        requests=len(r["requests"]),
        output_blocks=output_blocks,
        steps=len(ticks),
        pcm_lag_ms=stats(ms(s["read"] - s["due"]) for s in r["audio"]["blocks"]),
        **metrics,
    )


def aggregate(rows):
    families = {}
    for key in sorted({r["family"] for r in rows}):
        sub = [r for r in rows if r["family"] == key]
        families[key] = [sum(r["success"] for r in sub), len(sub)]
    totals = {
        k: sum(r.get(k, 0) for r in rows)
        for k in (
            "success",
            "false_confirmation",
            "disturbed",
            "observed",
            "requests",
            "old_commands",
            "overlap",
            "reply_cut",
        )
    }
    values = {
        k: stats(r.get(k) for r in rows)
        for k in (
            "input_to_hold_ms",
            "detection_to_hold_ms",
            "end_to_transcript_ms",
            "travel_mm",
            "transcript_to_dispatch_ms",
        )
    }
    return dict(
        n=len(rows),
        families=families,
        **totals,
        **values,
        statuses=dict(Counter(r["status"] for r in rows)),
    )


def group(folder):
    meta = read(folder / "manifest.json")
    return [
        meta,
        [read(folder / f"{i:03}" / "record.json") for i in range(len(meta["cases"]))],
    ]


def pack(root, out, plan):
    path = out / ARCHIVE
    with lzma.open(path, "xt", preset=4, encoding="utf8") as f:
        for name in plan["batches"]:
            assert re.fullmatch("[a-z0-9-]+", name)
            run = root / name
            m, rs = group(run)
            assert plan["restarts"].get(name, []) == restarts(run)
            for rel, h in m["version"]["sources"].items():
                assert ".." not in Path(rel).parts and not Path(rel).is_absolute()
                p = (
                    root / (name + "-src") / Path(rel).name
                    if rel.startswith("scripts/rua_voice/")
                    else ROOT / rel
                )
                assert fingerprint(p) == h
            f.write(
                json.dumps(
                    [name, m, rs],
                    ensure_ascii=False,
                    allow_nan=False,
                    separators=(",", ":"),
                )
                + "\n"
            )
    path.with_suffix(".xz.sha256").write_text(f"{fingerprint(path)}  {ARCHIVE}\n")


def review(root, plan, models=None):
    memory = None
    if models:
        sys.path[:0] = [
            str(ROOT / f)
            for f in (
                "src",
                "scripts/rua_voice",
                "scripts/rua_stream",
                "scripts/rua_transfer",
                "scripts/rua_console",
            )
        ]
        from listener import recognizer
        from synth import renderer
        import cv2

        cv2.setNumThreads(1)
        memory = (recognizer(models), renderer(models))
    path = root / ARCHIVE
    assert path.with_suffix(".xz.sha256").read_text().split()[0] == fingerprint(path)
    results, versions, stimuli = {}, {}, {}
    if plan["frozen"]:
        protocol = read(root / "protocol-new.json")
        assert digest(protocol) == plan["protocol"]
    with lzma.open(path, "rt", encoding="utf8") as f:
        for batch in plan["batches"]:
            line = f.readline(128 << 20)
            assert line.endswith("\n")
            name, m, records = json.loads(line)
            assert name == batch and name not in results
            check_restart(records, plan["restarts"].get(name, []))
            v = versions[name] = m["version"]
            assert v["mode"] in ("endpoint", "barge") and v["server"] == spec(
                v["profile"]
            )
            assert (v["hz"], v["pcm_rate"], v["block_ms"]) == (20, 16000, 20)
            active = name in plan["candidates"]
            if active:
                for rel, h in v["sources"].items():
                    assert (
                        not Path(rel).is_absolute()
                        and ".." not in Path(rel).parts
                        and fingerprint(ROOT / rel) == h
                    )
                shared = [m["cases"], v["sources"], v["response"], v["packages"]]
                assert shared == stimuli.setdefault(m["split"], shared)
                if m["split"] == "new":
                    assert (
                        digest(m) == protocol["groups"][v["profile"] + "-" + v["mode"]]
                    )
            rows = []
            for i, (c, r) in enumerate(zip(m["cases"], records, strict=True)):
                try:
                    rows.append(score(c, r, v, memory if active else None))
                except Exception as exc:
                    raise RuntimeError(f"Evidence error {name} at {i}") from exc
            results[name] = dict(rows=rows, summary=aggregate(rows))
            print(name, results[name]["summary"]["families"], flush=True)
        assert not f.read(1)
    for first, second in plan["frozen"]:
        assert versions[first] == versions[second]
    return dict(study=digest(plan), batches=results)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--pack-root", type=Path)
    ap.add_argument("--simulate", type=Path, metavar="SPEECH_MODELS")
    a = ap.parse_args()
    plan = read(a.report / "study.json")
    if a.pack_root:
        pack(a.pack_root, a.report, plan)
    value = review(a.report, plan, a.simulate)
    summary = a.report / "summary.json"
    if a.pack_root:
        with summary.open("x", encoding="utf8") as f:
            json.dump(value, f, indent=2, ensure_ascii=False, allow_nan=False)
            f.write("\n")
    assert value == read(summary)
    print("Verified speech, camera decisions and physical outcomes.")


if __name__ == "__main__":
    main()
