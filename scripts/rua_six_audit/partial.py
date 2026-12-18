"""Retain a cut-off trace as evidence. Never synthesize an end state or a score."""

from hashlib import sha256
import json

from rua_dojo.protocol import read
from rua_dojo.records import capture as trace, slots
from rua_pending.protocol import design
from verify_rua_pending import dispatch_matches
from verify_rua_dojo import check_result
from .grade import check_part
from .live import audit_jobs


def capture(root, label):
    info = read(root / label / "recovery.json")
    origin = root.parent / label
    paths = slots(origin)[info["segments"] :]
    journal = origin / "evaluation" / f"episode-{info['interrupted_layout']:03d}.jsonl"
    assert sha256(journal.read_bytes()).hexdigest() == info["abandoned_sha256"]
    stage = root / ("prefix" if label == "rapid-frames-27b" else "prefix-" + label)
    cursor = stage / "resume-cursor.json"
    assert sha256(cursor.read_bytes()).hexdigest() == info["cursor_sha256"]
    messages = list(map(json.loads, journal.read_text().splitlines()))
    return dict(
        receipt=info,
        native=read(stage / "native-prefix.json"),
        policy=[trace(f) for f in paths],
        jobs=[
            list(map(json.loads, (f.parent / "jobs.jsonl").read_text().splitlines()))
            for f in paths
            if (f.parent / "jobs.jsonl").is_file()
        ],
        client=messages,
        memory=read(root.parent / (label + "-placement.json")),
        samples=[
            list(map(int, line.split(",")))
            for line in (root.parent / (label + "-smi.csv")).read_text().splitlines()
            if line
        ],
    )


def verify(data, root=None):
    part = data["interruption"]
    proof = part["receipt"]
    j = proof["interrupted_layout"]
    rapid = data["label"] == "rapid-frames-27b" and j == 5
    native = data["label"] == "margins-patterns-27b" and j == 2
    assert rapid or native or (data["label"] == "sense-words-27b" and j == 1)
    missing = proof.get("unconfirmed_dispatches", 0)
    assert missing == int(native)
    assert proof["completed_prefix"] == list(range(j))
    assert check_result(part["native"]) == check_result(data["native"])[:j]
    assert len(proof["prefix_videos"]) == 3 * j
    assert part["memory"]["setting"] == data["memory"]["setting"]
    assert part["samples"] and all(
        0 < used < total and 0 <= free <= total and 0 <= work <= 100
        for total, used, free, work in part["samples"]
    )
    segments = proof["segments"]
    assert sum(len(x) - 1 for x in data["client"][:j]) == sum(
        map(len, data["policy"][:segments])
    )
    assert [len(x) for x in part["policy"]] == proof["uncompleted_steps"]
    assert len(part["policy"]) == (2 if rapid else 1)
    assert len(part["jobs"]) == (2 if rapid else 0)
    assert part["policy"][-1][-1]["terminal"] is None
    assert part["policy"][-1][-1]["action"] is not None
    assert len(part["client"]) + missing == sum(proof["uncompleted_steps"])
    if not rapid:
        from .grade import requests

        rows = part["policy"][0]
        check_part(rows)
        if native:
            assert rows[0]["instruction"] == data["policy"][j][0]["instruction"]
            assert len(rows) == 76 and rows[-1]["action"] is not None
        else:
            assert rows[0]["instruction"] == requests()["fresh"][j]
        previous = 0
        for row, msg in zip(rows[: len(rows) - missing], part["client"], strict=True):
            if native:
                assert msg["words"] == msg["original"]
            assert (
                msg["generation"] == 0
                and msg["seq"] == row["tick"]
                and msg["valid"]
                and msg["update"] is None
            )
            dispatch_matches(row, msg, previous)
            previous = msg["completed"]
        if root is not None:
            if native:
                from rua_margins.controller import Controller
            else:
                from rua_sense.controller import Controller
            from .replay import replay

            replay(
                root.parent / data["label"] / f"{segments:03d}",
                rows,
                controller=Controller,
                forms=True,
                sense=True,
                margins=native,
            )
        return
    previous = at = 0
    for n, rows in enumerate(part["policy"]):
        check_part(rows, streaming=True)
        jobs = part["jobs"][n]
        log = part["client"][at : at + len(rows)]
        audit_jobs(rows, log, jobs)
        if n:
            assert rows[0]["instruction"] == design()["requests"][j]["replacement"]
        for row, msg in zip(rows, log, strict=True):
            assert msg["seq"] == at and msg["generation"] == n
            dispatch_matches(row, msg, previous)
            if not msg["valid"]:
                assert msg["committed"] is None and not n and row is rows[-1]
            previous = msg["completed"]
            at += 1
        if root is not None:
            from rua_rapid.controller import Controller
            from rua_spancheck.planner import decide
            from .replay import replay

            replay(
                root.parent / data["label"] / f"{segments + n:03d}",
                rows,
                jobs=jobs,
                controller=Controller,
                planner=decide,
            )
