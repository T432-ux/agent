"""Check independent endpoint classification and conditional reuse of saved trajectories."""

import argparse
from collections import Counter
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import shutil

from rua_scope import experiment as job
from rua_scope.contract import packet, policy
from rua_scope.contrasts import PAIRS
from rua_pairs import matched
from rua_runs import restarts, store
import verify_rua_revisit as recovery
from verify_rua_transfer import digest, read

REPORT = recovery.REPORT / "scope"
INDICATORS = ("native", "complete", "wrong_motion", "false_confirmation")
if not __debug__:
    raise RuntimeError("Run with assertions")


def prompts(mapping):
    summary = {}
    for name, offset in (("en", 1), ("zh", 2)):
        rows = [(d[0], mapping[d[offset]]) for d in PAIRS]
        summary[name] = dict(
            n=len(rows),
            correct=sum(a == b for a, b in rows),
            by_class={k: dict(Counter(b for a, b in rows if a == k)) for k in "BRPSX"},
            errors=[
                dict(words=d[offset], expected=d[0], answer=y)
                for d, (x, y) in zip(PAIRS, rows, strict=True)
                if x != y
            ],
        )
    return summary


def merge(rows, answers, branches):
    selected = []
    outputs = []
    for i, row in enumerate(rows):
        choice = answers[row["language"]]
        continuation = branches.get(str(i))
        if continuation is not None:
            assert row["confirmed"]
            assert all(
                row[k] == continuation[k]
                for k in ("language", "suite", "index", "state")
            )
        # Limit gate inputs explicitly. A missing branch is different from X after motion.
        state = dict(route=row["route"], confirmed=row["confirmed"])
        effect = policy(state, choice, True if continuation is not None else None)
        if effect == "keep":
            output = row
        elif effect == "revisit":
            assert continuation is not None
            output = continuation
        else:
            assert effect == "withdraw"
            output = dict(
                row, confirmed=False, complete=False, false_confirmation=False
            )
        outputs.append(output)
        selected.append(dict(i=i, route=row["route"], endpoint=choice, decision=effect))
    stats = {}
    for k in INDICATORS:
        stats[k] = matched(
            *({i: r[k] for i, r in enumerate(data)} for data in (rows, outputs))
        )
    called = [q["i"] for q in selected if q["decision"] == "revisit"]
    return dict(
        counts=dict(Counter(q["decision"] for q in selected)),
        motions=sum(branches[str(i)]["motion"] for i in called),
        decisions=selected,
        outcomes=stats,
    )


def classify(folder, source):
    r = read(folder / "protocol.json")
    assert datetime.fromisoformat(r["when"]).tzinfo
    spec = r["plan"]
    assert job.manifest(source, spec["model"]) == spec
    data = read(folder / "predictions.json")
    assert data["registered"] == digest(r)
    records = data["requests"]
    recovery.base.check_restart(records, data["restarts"])
    choices = {}
    for words, pred in zip(spec["cases"], records, strict=True):
        recovery.base.check_request(pred, 0, pred["end"], 4)
        assert pred["text"] in tuple(spec["output_classes"])
        body = packet(words, job.reader.ALIAS)
        raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        assert sha256(raw).hexdigest() == pred["request_sha256"]
        assert words not in choices
        choices[words] = pred["text"]
    return choices, dict(
        model=spec["model"],
        plan=digest(r),
        archive=digest(data),
        requests=len(records),
        time_ms=recovery.base.stats([(v["end"] - v["sent"]) / 1e6 for v in records]),
        contrasts=prompts(choices),
    )


def compute(d, source, eyes, rv):
    answers, summary = classify(d, source)
    truth = recovery.verify(rv, read(rv / "study.json"), source, eyes)
    assert truth == read(rv / "summary.json")
    batches = read(source / "summary.json")["batches"]
    results = {}
    for k in read(d / "protocol.json")["plan"]["target_groups"]:
        label = "27b-" + k
        if label not in truth["batches"]:
            continue
        rows = batches[k]["rows"]
        branches = truth["batches"][label]["branches"]
        results[k] = dict(
            withdraw_only=merge(rows, answers, {}),
            restricted_revisit=merge(rows, answers, branches),
        )
    assert results
    return summary | dict(batches=results)


def pack(report, raw, reg):
    report.mkdir(parents=True)
    shutil.copy2(reg, report / "protocol.json")
    m = read(reg)
    assert m["plan"] == read(raw / "manifest.json")
    replies = [
        read(raw / f"{i:03}" / "record.json") for i in range(len(m["plan"]["cases"]))
    ]
    store(
        report / "predictions.json",
        dict(registered=digest(m), restarts=restarts(raw), requests=replies),
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--source", type=Path, default=recovery.base.REPORT)
    ap.add_argument("--inspection", type=Path, default=recovery.eyes.REPORT)
    ap.add_argument("--revisit", type=Path, default=recovery.REPORT)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--pack-root", type=Path)
    ap.add_argument("--protocol", type=Path)
    a = ap.parse_args()
    if a.pack_root:
        if not a.protocol:
            ap.error("Provide the registered plan")
        pack(a.report, a.pack_root, a.protocol)
    result = compute(a.report, a.source, a.inspection, a.revisit)
    if a.pack_root:
        store(a.report / "summary.json", result)
    assert result == read(a.report / "summary.json")
    print(
        result["model"],
        result["time_ms"],
        {k: v["correct"] for k, v in result["contrasts"].items()},
    )
    for k, dd in result["batches"].items():
        for variant, x in dd.items():
            print(
                k,
                variant,
                x["counts"],
                x["motions"],
                [t["right"] for t in x["outcomes"].values()],
            )
