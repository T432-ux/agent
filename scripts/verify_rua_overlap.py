"""Audit a concurrent picker run, including the check before any object motion."""

import argparse
from functools import partial
from hashlib import sha256
import json
import lzma
from pathlib import Path
from unittest.mock import patch

from rua_runs import store
from rua_scope import contract
from rua_scope.reader import reader
import verify_rua_unified as base
from verify_rua_transfer import read, digest

REPORT = base.REPORT / "desk/overlap"
MAX_AGE = 2_500_000_000
LEAD = 300_000_000

if not __debug__:
    raise RuntimeError("Assertions required")


def rejection(turn, text, expired):
    if turn["tool"] == "X":
        return None
    if expired:
        return "The visual decision is too old"
    if text is not None and turn["tool"] in ("B", "R") and text != turn["tool"]:
        return "The destination check cannot certify that type of receiver with this picker"
    return None


def timing(p, mode):
    v = p["preview"]
    first = p["turns"][0]
    visual = first["request"]
    start = first["begin"]
    assert p["begin"] <= v["stamp"] <= start - LEAD
    assert (
        start
        <= v["ready"]
        <= visual["sent"]
        <= visual["end"]
        <= v["verified_at"]
        <= v["accepted"]
        <= first["end"]
    )
    assert type(v["expired"]) is bool
    if v["expired"]:
        assert v["accepted"] - v["stamp"] > MAX_AGE
    else:
        assert v["verified_at"] - v["stamp"] <= MAX_AGE
    q = v["scope"]
    assert mode in ("ahead", "checked") and (q is not None) == (mode == "checked")
    concurrent = 0
    text = None
    if q is not None:
        base.check_request(q, start, v["verified_at"], 4)
        text = q["text"]
        assert text in ("B", "R", "P", "S", "X")
        encoded = json.dumps(
            contract.packet(p["instruction"], reader.ALIAS),
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode()
        assert sha256(encoded).hexdigest() == q["request_sha256"]
        concurrent = max(
            0, min(q["end"], visual["end"]) - max(q["sent"], visual["sent"])
        )
    conflicts = []
    for i, turn in enumerate(p["turns"]):
        reason = rejection(turn, text, i == 0 and v["expired"])
        if reason:
            assert (
                not turn["moved"] and not turn["steps"] and turn["dispatched"] is None
            )
            assert turn["outcome"] == dict(status="Refusal", reason=reason, requests=[])
            if not (i == 0 and v["expired"]):
                conflicts.append(i)
        else:
            assert turn["outcome"]["reason"] not in (
                "The visual decision is too old",
                "The destination check cannot certify that type of receiver with this picker",
            )
    moved = p["turns"][-1]["dispatched"]
    return dict(
        class_vote=text,
        vetoed=bool(conflicts),
        conflicts=conflicts,
        expired=v["expired"],
        camera_ms=base.ms(v["stamp"] - p["begin"]),
        lead_ms=base.ms(start - v["stamp"]),
        preparation_ms=base.ms(v["ready"] - start),
        first_tool_ms=base.ms(first["end"] - start),
        first_motion_ms=base.ms(moved - start) if moved is not None else None,
        visual_ms=base.ms(visual["end"] - visual["sent"]),
        language_ms=None if q is None else base.ms(q["end"] - q["sent"]),
        overlap_ms=base.ms(concurrent) if q else None,
        text_in=q["input_tokens"] if q else 0,
        text_out=q["output_tokens"] if q else 0,
    )


def replay(t, data, v):
    """Regenerate the visual packets on the original path without a clock or HTTP."""
    from rua_overlap import agent

    def initial(frame, state, words, profile, advance):
        scene, turn = agent.point.choose(frame, state, words, profile, None, advance)
        return scene, turn, data[0]["preview"]

    # Reconstruct the unoptimized packet, so any changed projection or prompt fails.
    with patch.object(agent.point, "play", partial(agent.play, start=initial)):
        base.replay(t, data, v)


def group(rows, clocks):
    assert len(rows) == len(clocks)
    return dict(
        n=len(rows),
        expired=sum(c["expired"] for c in clocks),
        vetoed=sum(c["vetoed"] for c in clocks),
        after_veto=sum(
            r["complete"] and c["vetoed"] for r, c in zip(rows, clocks, strict=True)
        ),
        after_veto_moved=sum(
            r["moved"] and c["vetoed"] for r, c in zip(rows, clocks, strict=True)
        ),
        requests=sum(
            r["requests"] + int(c["class_vote"] is not None)
            for r, c in zip(rows, clocks, strict=True)
        ),
        **{k: base.stats(c[k] for c in clocks) for k in clocks[0] if k.endswith("_ms")},
    )


def verify(folder, study, source=None, simulate=()):
    names = study["batches"]
    assert set(simulate) <= set(names)
    mode = study["preview"]
    assert study["schema"] == "rua-overlap-1"
    # Keep the exact task, controller, geometry, evidence, and terminal checks.
    parent = base.review(folder, study | dict(schema="rua-desk-1"), source)
    result = dict(
        study=digest(study), batches=parent["batches"], groups=parent["groups"]
    )
    if simulate:
        from rua_overlap import experiment as job

        job.grid.cv2.setNumThreads(1)
    with lzma.open(folder / base.ARCHIVE, "rt", encoding="utf8") as f:
        for name in names:
            k, m, _, episodes = json.loads(f.readline())
            v = m["version"]
            assert name == k and v["preview"] == mode
            assert v["lead_ns"] == LEAD and v["age_ns"] == MAX_AGE
            assert v["reader"] == (reader.version("4b") if mode == "checked" else None)
            assert all(
                "scripts/rua_" + s + ".py" in v["sources"]
                for s in (
                    "overlap/agent",
                    "overlap/experiment",
                    "preview/session",
                    "observe/current",
                    "scope/contract",
                    "scope/reader",
                    "focus/reader",
                )
            )
            if name in simulate:
                assert m == job.manifest(v["release"], m["split"], mode=mode)
            timing_rows = []
            for t, rec in zip(m["tasks"], episodes, strict=True):
                timing_rows.append(timing(rec[0], mode))
                if name in simulate:
                    replay(t, rec, v)
            stats = result["batches"][name]
            stats["concurrent"] = group(stats["rows"], timing_rows)
            stats["clock"] = timing_rows
        assert not f.read(1)
    return result


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--pack-root", type=Path)
    ap.add_argument("--libero-source", type=Path)
    ap.add_argument("--simulate", nargs="*")
    a = ap.parse_args()
    s = read(a.report / "study.json")
    if a.pack_root:
        if not a.libero_source:
            ap.error("The initial source is required")
        base.pack(a.report, s, a.pack_root, a.libero_source)
    run = () if a.simulate is None else a.simulate or s["batches"]
    result = verify(a.report, s, a.libero_source, run)
    if a.pack_root:
        store(a.report / "summary.json", result)
    assert read(a.report / "summary.json") == result
    for k, b in result["batches"].items():
        print(
            k,
            [
                b["summary"][j]
                for j in (
                    "n",
                    "native",
                    "complete",
                    "wrong_motion",
                    "false_confirmation",
                )
            ],
            [b["concurrent"][j] for j in ("vetoed", "after_veto", "expired")],
            b["concurrent"]["first_motion_ms"],
        )
