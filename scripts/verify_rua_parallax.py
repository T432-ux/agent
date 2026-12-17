"""Offline wrist evidence. Never reinterpret official scores as contact labels."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
import lzma
import math
from pathlib import Path
import re

from rua_runs import store
from verify_rua_dojo import (
    ARCHIVE,
    REPORT,
    ROOT,
    check_result,
    check_resume,
    digest,
    grade,
    read,
    stats,
)

if not __debug__:
    raise RuntimeError("Use normal Python")
PATH = REPORT / "parallax"
NAME = "checks.jsonl.xz"


def sources():
    return {
        str(p.relative_to(ROOT)): sha256(p.read_bytes()).hexdigest()
        for p in sorted((ROOT / "scripts/rua_parallax").glob("*.py"))
    }


def register(root, tags, out):
    if len(tags) != len(set(tags)):
        raise ValueError("Duplicate group")
    versions = {}
    for tag in tags:
        path = root / tag / "protocol.json"
        if not path.is_file():
            path = root / (tag + "-protocol.json")
        versions[tag] = digest(read(path)["protocol"])
    store(
        out,
        dict(
            when=datetime.now(timezone.utc).isoformat(),
            sources=sources(),
            protocols=versions,
            development="feedback27-dev-c18-v2",
            question="Can the lift check distinguish the same simulated reach before and after contact?",
            comparison="Count every complete pair. For each detector count before votes, after votes, and paired separation. Also report pairs in successful episodes separately. After frames are weak positives only there. Report unmatched reaches, failed episodes, missing evidence and actual position differences. Keep all native scores unchanged.",
        ),
    )


def events(rows):
    binding = before = None
    pairs = []
    for i, row in enumerate(rows):
        for ev in row["events"]:
            if ev["event"] == "bind":
                assert binding is None
                binding = ev
            if ev["event"] == "arrive" and ev["phase"] == "approach":
                assert binding and not before and binding["side"] == ev["side"]
                before = row
            if ev["event"] == "lift":
                assert before and binding
                assert [
                    t["phase"]
                    for r in rows[before["tick"] : i + 1]
                    for t in r["events"]
                    if t["event"] == "arrive"
                ] == ["approach", "lower", "close", "lift"]
                pairs.append((binding, before, row, ev))
                binding = before = None
    return pairs, binding is not None


def validate(r):
    raw = r["prior"]
    assert raw["seen"] == (raw["wrist"] >= 90 or raw["hand"] >= 12)
    assert r["vote"] == (raw["elevated"] and raw["seen"])
    assert (r["signal"] is None) == (r["wide"] is None) == bool(r["error"])
    for field, key in (("wide", "broad"), ("signal", "confirmed")):
        proof = r[field]
        if proof is None:
            assert r[key] is False
            continue
        for k in ("held", "rest"):
            d = proof[k]
            assert 0 <= d["hit"] <= d["pixels"] and d["pixels"] >= 64
            assert d["share"] == d["hit"] / d["pixels"]
        delta = proof["held"]["share"] - proof["rest"]["share"]
        assert proof["margin"] == delta
        assert r[key] == (proof["held"]["share"] >= 0.5 and delta >= 0.25)


def check(candidate, original):
    binding, before, after, ev = original
    assert candidate["bind"] == binding
    link = binding["side"] + "_ee_pose"
    for name, row in (("before", before), ("after", after)):
        test = candidate[name]
        assert test["images"] == row["images"] and test["tick"] == row["tick"]
        assert row["saved"] and test["link"] == row["state"][link][:3]
        xyz = [
            v + 0.145 * axis[0]
            for v, axis in zip(test["link"], test["basis"], strict=True)
        ]
        assert math.dist(xyz, test["prior"]["xyz"]) < 1e-8
        assert test["prior"]["elevated"] == (
            xyz[2] > binding["pick"]["floor"] + binding["pick"]["offset"] + 0.047
        )
        validate(test)
    assert all(v == ev[k] for k, v in candidate["after"]["prior"].items())
    assert candidate["distance"] == math.dist(
        candidate["before"]["prior"]["xyz"], candidate["after"]["prior"]["xyz"]
    )


def metrics(rows):
    out = dict(
        n=len(rows),
        separation_mm=stats([1000 * r["distance"] for r in rows]),
        no_measurement=sum(
            bool(r[k]["error"]) for r in rows for k in ("before", "after")
        ),
    )
    for op in ("vote", "broad", "confirmed"):
        out[op] = dict(
            before=sum(r["before"][op] for r in rows),
            after=sum(r["after"][op] for r in rows),
            separated=sum(not r["before"][op] and r["after"][op] for r in rows),
        )
    return out


def verify(name, plan, native, histories, data):
    result = grade(plan, native, histories)
    assert (
        result["aligned"] and not result["extra"] and not result["requested"]["missing"]
    )
    assert len(data) == len(histories)
    attempts = check_result(native)
    passed, pairs, incomplete = [], [], 0
    for i, (rows, item) in enumerate(zip(histories, data, strict=True)):
        expected, partial = ([], False) if isinstance(rows, dict) else events(rows)
        assert item["id"] == i and item["partial"] == partial
        incomplete += partial
        for candidate, ref in zip(item["pairs"], expected, strict=True):
            check(candidate, ref)
            pairs.append(candidate)
            if attempts[i]["success"]:
                passed.append(candidate)
    return dict(
        group=name,
        episodes=len(histories),
        with_pairs=sum(bool(r["pairs"]) for r in data),
        partial=incomplete,
        native=sum(r["success"] for r in attempts),
        all=metrics(pairs),
        successful_episodes=metrics(passed),
    )


def reconstruct(folder, histories):
    from rua_parallax.pairs import collect
    import cv2

    cv2.setNumThreads(1)
    data = []
    for i, recorded in enumerate(histories):
        if isinstance(recorded, dict):
            data.append(dict(id=i, partial=False, pairs=[]))
            continue
        root = folder / f"{i:03d}"
        assert (
            list(map(json.loads, (root / "policy.jsonl").read_text().splitlines()))
            == recorded
        )
        pairs, partial = collect(root)
        data.append(dict(id=i, partial=partial, pairs=pairs))
    return data


def registration(name, known, history):
    """A joined trace can only inherit its own pre-registered, unchanged runtime."""
    if name in known:
        return name
    if len(history) != 1 or history[0].get("runtime"):
        raise ValueError("No registration for this run")
    original = history[0]["parts"][0]
    if name != original + "-joined" or original not in known:
        raise ValueError("Cannot transfer a different run's registration")
    return original


def process(a):
    book = read(a.report / "protocol.json")
    assert sources() == book["sources"]
    groups = a.pack or read(a.report / "study.json")["groups"]
    assert groups and len(set(groups)) == len(groups)
    used = set()
    assert all(re.fullmatch(r"[a-z0-9-]+", k) for k in groups)
    study = read(a.dojo / "study.json")
    archive = a.dojo / ARCHIVE
    assert sha256(archive.read_bytes()).hexdigest() == study["sha256"]
    assert set(groups) <= set(study["current"])
    checks = a.report / NAME
    if not a.pack:
        plan = read(a.report / "study.json")
        assert plan["sha256"] == sha256(checks.read_bytes()).hexdigest()
        assert plan["protocol"] == digest(book)
    summaries = {}
    with (
        lzma.open(archive, "rt") as raw,
        lzma.open(checks, "xt" if a.pack else "rt", encoding="utf8") as out,
    ):
        for line in raw:
            name, record, native, histories, *history = json.loads(line)
            if name not in groups:
                continue
            p = record["protocol"]
            source = registration(name, book["protocols"], history)
            assert source not in used and digest(p) == book["protocols"][source]
            used.add(source)
            if history:
                assert len(history) == 1
                check_resume(history[0], p, native, histories)
            if a.pack:
                evidence = reconstruct(a.local_root / name, histories)
                out.write(
                    json.dumps([name, evidence], allow_nan=False, separators=(",", ":"))
                    + "\n"
                )
            else:
                tag, evidence = json.loads(out.readline())
                assert tag == name
                if a.local_root:
                    assert evidence == reconstruct(a.local_root / name, histories)
            summary = verify(name, p, native, histories, evidence)
            summaries[name] = summary
            compact = summary["successful_episodes"]
            print(
                name,
                summary["all"]["n"],
                "pairs,",
                compact["n"],
                "in completed tasks",
                compact["vote"],
                compact["confirmed"],
                flush=True,
            )
        assert set(summaries) == set(groups)
        if not a.pack:
            assert not out.read(1)
    if a.pack:
        store(
            a.report / "study.json",
            dict(
                groups=groups,
                protocol=digest(book),
                sha256=sha256(checks.read_bytes()).hexdigest(),
            ),
        )
        store(a.report / "summary.json", summaries)
    assert summaries == read(a.report / "summary.json")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    action = ap.add_mutually_exclusive_group()
    action.add_argument("--register", nargs="+")
    action.add_argument("--pack", nargs="+")
    ap.add_argument("--dojo", type=Path, default=REPORT)
    ap.add_argument("--report", type=Path, default=PATH)
    ap.add_argument("--local-root", type=Path)
    a = ap.parse_args()
    if (a.register or a.pack) and not a.local_root:
        ap.error("Supply the raw run directory")
    if a.register:
        a.report.mkdir(parents=True, exist_ok=True)
        register(a.local_root, a.register, a.report / "protocol.json")
    else:
        process(a)


if __name__ == "__main__":
    main()
