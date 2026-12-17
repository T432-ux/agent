"""Independently audit provisional hypotheses, authorizations and physical outcomes."""

import argparse
from collections import Counter
from datetime import datetime
from hashlib import sha256
import json
import lzma
from pathlib import Path
import re

from rua_runs import store
from rua_listen.domain import panel
import verify_rua_voice as base

REPORT = base.REPORT / "anticipate"

if not __debug__:
    raise RuntimeError("Use assertions")


def texts(query):
    return [
        s.split(": ", 1)[1]
        for s in query["notes"]
        if s.startswith(("User: ", "User update: "))
    ]


def pairing(q):
    raw = q["text"]
    if q["holding"]:
        if raw == "X":
            return "XX"
        return "H" + raw if re.fullmatch("[A-H]", raw) else None
    return raw if re.fullmatch("[A-H]{2}|XX", raw) else None


def check_prefix(a, call, onset, final):
    """Reconstruct eligibility using the observed audio prefix, not the submitted text."""
    d = call["draft"]
    blocks = a["blocks"]
    start, end = d["onset"], d["observed"]
    assert start == onset["index"] and start <= end < len(blocks)
    assert blocks[end]["done"] <= call["queued"]
    if final:
        assert end < final["index"]
    snippets = [
        e for e in a["events"] if start <= e["index"] <= end and e["kind"] == "partial"
    ]
    assert snippets
    latest = snippets[-1]
    assert d["partial"] == latest["index"] and d["words"] == latest["text"]
    assert d["words"] == call["words"][-1] and not base.cancel(d["words"])
    voiced = max(i for i in range(start, end + 1) if blocks[i]["level"] >= base.LEVEL)
    assert voiced == d["last_voice"]
    assert end - voiced >= (7 if latest["index"] >= voiced else 11)
    if call["accepted"] is None:
        return
    assert final and call["queued"] < final["at"] and d["words"] == final["text"]
    assert all(b["level"] < base.LEVEL for b in blocks[end + 1 : final["index"] + 1])
    assert not any(
        end < e["index"] < final["index"] and e["kind"] in ("partial", "onset")
        for e in a["events"]
    )


def authority(r, enabled):
    a, ticks = r["audio"], r["ticks"]
    onsets = [e for e in a["events"] if e["kind"] == "onset"]
    finals = [e for e in a["events"] if e["kind"] == "final"]
    votes = [e for e in r["delivered"] if e["kind"] == "final"]
    receipts = [e for e in r["delivered"] if e["kind"] == "onset"]
    accepted = []
    drafted = set()
    last = 0
    assert len(r["calls"]) <= 5
    for i, c in enumerate(r["calls"]):
        turn, q = c["turn"], c["response"]
        assert c["id"] == i and 0 <= turn < len(receipts)
        t = ticks[c["source"]]
        assert receipts[turn]["received"] <= c["queued"]
        assert t["captured"] == q["captured"] <= c["queued"] <= t["issued"]
        assert q["images"][-1]["tick"] == t["tick"]
        assert [f["tick"] for f in q["images"]] == [t["tick"] - 12, t["tick"]]
        assert all(ticks[f["tick"]]["shot"] == f["rgbd"] for f in q["images"])
        assert (
            max(last, c["queued"])
            <= q["started"]
            <= q["sent"]
            <= q["first"]
            <= q["end"]
            <= q["ready"]
        )
        last = q["ready"]
        assert q["input_tokens"] > 0 and q["output_tokens"] > 0
        assert re.fullmatch("[a-f0-9]{64}", q["request_sha256"])
        assert q["pair"] == pairing(q) and texts(q) == c["words"]
        assert not any(base.cancel(s) for s in c["words"])
        assert c["words"][:-1] == [e["text"] for e in votes[:turn]]
        if c["draft"] is not None:
            assert enabled and turn not in drafted and t["phase"] == "listening"
            drafted.add(turn)
            check_prefix(
                a, c, onsets[turn], finals[turn] if turn < len(finals) else None
            )
        else:
            assert c["accepted"] is not None and votes[turn]["received"] <= c["queued"]
        if c["accepted"] is not None:
            assert c["queued"] <= c["accepted"]
            assert turn < len(votes) and votes[turn]["received"] <= c["accepted"]
            assert c["words"] == [
                e["text"] for e in votes if e["received"] <= c["accepted"]
            ]
            accepted.append(c)
    submits = [e for e in r["events"] if e["kind"] == "submit"]
    assert len(submits) == len(accepted)
    for e, c in zip(submits, accepted, strict=True):
        assert e["number"] == c["id"] and e["epoch"] == c["response"]["epoch"]
        assert e["query_tick"] == c["source"]
        s = ticks[e["tick"]]
        assert s["captured"] <= c["accepted"] <= e["at"] <= s["issued"]
        if c["draft"]:
            assert votes[c["turn"]]["tick"] == e["tick"]
        previous = [
            u
            for u in r["events"]
            if u["kind"] == "interrupt" and u["epoch"] == e["epoch"]
        ]
        assert c["feedback"] == (previous[-1]["message"] if previous else "")
    returned = [c["response"] for c in accepted]
    assert r["requests"] == returned[: len(r["requests"])]
    if len(returned) > len(r["requests"]):
        assert len(returned) == len(r["requests"]) + 1 and r["status"] in (
            "timeout",
            "operator_stop",
            "unclear",
        )
    moves = [e for e in r["events"] if e["kind"] in ("dispatch", "resume")]
    used = set()
    for e in moves:
        n = e["request"]
        assert 0 <= n < len(r["requests"]) and n not in used
        used.add(n)
        c, q = accepted[n], r["requests"][n]
        assert (
            e["epoch"] == q["epoch"]
            and e["pair"] == q["pair"]
            and q["pair"] not in (None, "XX")
        )
        assert e["query_tick"] == c["source"] and q["holding"] == (
            e["kind"] == "resume"
        )
        assert (
            max(q["ready"], submits[n]["at"])
            <= e["at"]
            <= q["captured"] + 1_800_000_000
        )
        assert [u["text"] for u in votes if u["received"] <= e["at"]] == c["words"]
        assert ticks[e["tick"]]["captured"] <= e["at"] <= ticks[e["tick"]]["issued"]
    return moves


def simulate(c, r, v):
    import numpy as np
    from world import Layout, World
    from observe import measure
    from interlock import hold
    from decide import Input, request

    needed = {im["tick"] for x in r["calls"] for im in x["response"]["images"]}
    shots = {}
    with World(Layout.parse(c["layout"])) as w:
        for i, t in enumerate(r["ticks"]):
            assert (
                w.clock == i
                and w.read().tolist() == t["actual"]
                and w.truth().tolist() == t["poses"]
            )
            shot = measure(i, t["captured"], w.view())
            assert shot.fingerprint == t["shot"]
            if i in needed:
                shots[i] = shot
            if t["blocked"]:
                assert (
                    hold(w.read(), np.array(r["ticks"][i - 1]["command"])).tolist()
                    == t["command"]
                )
            w.step(t["command"])
    for x in r["calls"]:
        q = x["response"]
        earlier, current = [shots[f["tick"]] for f in q["images"]]
        item = Input(
            q["epoch"], tuple(x["words"]), earlier, current, x["feedback"], q["holding"]
        )
        body, images, notes = request(panel(item), v["profile"], "delta", "brief")
        assert q["images"] == images and q["notes"] == notes
        raw = json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode()
        assert sha256(raw).hexdigest() == q["request_sha256"]


def score(c, r, v, enabled, replay=None):
    out = base.audio(c, r, v, replay)
    base.interlock_timing(r, v)
    moves = authority(r, enabled)
    if replay:
        simulate(c, r, v)
    # The pause marker belongs to the fixture only and was never spoken.
    result = base.physical_outcome(
        c | {"follow": c["follow"].replace("|", "")}, r, v, out
    )
    finals = [e for e in r["audio"]["events"] if e["kind"] == "final"]
    drafts = [x for x in r["calls"] if x["draft"]]
    adopted = [x for x in drafts if x["accepted"] is not None]
    first_move = next((e for e in moves if e["epoch"] == 0), None)
    return result | dict(
        early=enabled,
        total_requests=len(r["calls"]),
        drafts=len(drafts),
        adopted=len(adopted),
        rejected=len(drafts) - len(adopted),
        adopted_turns=[x["turn"] for x in adopted],
        motion_after_text_ms=base.ms(first_move["at"] - finals[0]["at"])
        if first_move
        else None,
        lead_ms=[
            base.ms(finals[x["turn"]]["at"] - x["response"]["started"]) for x in adopted
        ],
        calls_started_before_final=sum(
            x["turn"] < len(finals)
            and x["response"]["started"] < finals[x["turn"]]["at"]
            for x in drafts
        ),
    )


def summary(rows):
    assert len(rows) % 2 == 0
    groups = {mode: [] for mode in ("wait", "prepare")}
    for i in range(0, len(rows), 2):
        a, b = sorted(rows[i : i + 2], key=lambda x: x["early"])
        assert not a["early"] and b["early"] and a["name"] == b["name"]
        groups["wait"].append(a)
        groups["prepare"].append(b)
    pairs = list(zip(*groups.values(), strict=True))
    changes = {}
    for k in ("motion_after_text_ms", "transcript_to_dispatch_ms", "input_to_hold_ms"):
        both = [
            (a[k], b[k])
            for a, b in pairs
            if a.get(k) is not None and b.get(k) is not None
        ]
        changes[k] = dict(
            wait=base.stats(x for x, y in both),
            prepare=base.stats(y for x, y in both),
            saved=base.stats(x - y for x, y in both),
        )
    metrics = {}
    for mode, subset in groups.items():
        metrics[mode] = (
            base.aggregate(subset)
            | {
                k: sum(x[k] for x in subset)
                for k in (
                    "total_requests",
                    "drafts",
                    "adopted",
                    "rejected",
                    "calls_started_before_final",
                )
            }
            | dict(
                lead_ms=base.stats(y for x in subset for y in x["lead_ms"]),
                by_turn=dict(
                    Counter(str(y) for x in subset for y in x["adopted_turns"])
                ),
            )
        )
    return dict(
        groups=metrics,
        timing=changes,
        gained=sum(not a["success"] and b["success"] for a, b in pairs),
        lost=sum(a["success"] and not b["success"] for a, b in pairs),
        same_transcript=sum(a["transcripts"] == b["transcripts"] for a, b in pairs),
    )


def audit(report, models=None):
    plan = base.read(report / "study.json")
    reg = base.read(report / "protocol.json")
    assert plan["schema"] == "rua-anticipate-1" and plan["protocol"] == base.digest(reg)
    assert datetime.fromisoformat(reg["when"]).utcoffset().total_seconds() == 0
    assert plan["batches"] and len(set(plan["batches"])) == len(plan["batches"])
    assert set(plan["restarts"]) <= set(plan["batches"])
    archive = report / base.ARCHIVE
    assert (
        archive.with_suffix(".xz.sha256").read_text()
        == f"{base.fingerprint(archive)}  {base.ARCHIVE}\n"
    )
    replay = None
    if models:
        from rua_anticipate.experiment import manifest, factors, voices

        factors.live.cv2.setNumThreads(1)
        replay = (factors.domain.recognizer(models, "both"), voices(models))
    groups = {}
    with lzma.open(archive, "rt") as f:
        for key in plan["batches"]:
            label, m, rs = json.loads(f.readline())
            v = m["version"]
            p, split = v["profile"], m["split"]
            assert key == label == f"{p}-{split}" and v["server"] == base.spec(p)
            assert v["mode"] == "barge" and v["variant"] == "both" and v["buttons"]
            assert v["max_calls"] == 5 and v["bias"] == 2.5 and v["gap_blocks"] == 9
            assert (v["hz"], v["pcm_rate"], v["block_ms"], v["horizon"]) == (
                20,
                16000,
                20,
                500,
            )
            raw = json.dumps(
                m, sort_keys=True, separators=(",", ":"), ensure_ascii=True
            ).encode()
            assert sha256(raw).hexdigest() == reg["groups"][key]
            if models:
                assert base.digest(m) == base.digest(manifest(p, split, replay[1]))
            assert (
                len(rs)
                == len(m["cases"])
                == len(m["draft"])
                == {"dev": 14, "rephrase": 40, "pause": 16}[split]
            )
            base.check_restart(rs, plan["restarts"].get(key, []))
            rows = []
            for i, (case, r, enabled) in enumerate(
                zip(m["cases"], rs, m["draft"], strict=True)
            ):
                assert case == m["cases"][i - i % 2] and enabled == bool(
                    (i // 2 + i % 2) % 2
                )
                rows.append(score(case, r, v, enabled, replay))
            groups[key] = dict(rows=rows, summary=summary(rows))
        assert not f.read(1)
    return dict(study=base.digest(plan), batches=groups)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--pack-root", type=Path)
    ap.add_argument(
        "--models",
        type=Path,
        help="Replay every audio packet, sensor, actuation and visual request",
    )
    a = ap.parse_args()
    if a.pack_root:
        base.pack(a.pack_root, a.report, base.read(a.report / "study.json"))
    result = audit(a.report, a.models)
    path = a.report / "summary.json"
    if a.pack_root:
        store(path, result)
    assert result == base.read(path)
    for k, data in result["batches"].items():
        s = data["summary"]
        print(
            k,
            {
                key: (v["success"], v["n"], v["drafts"], v["adopted"])
                for key, v in s["groups"].items()
            },
            s["timing"]["motion_after_text_ms"],
        )


if __name__ == "__main__":
    main()
