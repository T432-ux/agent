"""Summarize native results independently from blue and red key telemetry."""

from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
import json
import lzma
from math import ceil
from statistics import median

from verify_rua_dojo import REPORT, read
from rua_runs import store

FOLDER = REPORT / "tap"


def quantiles(data):
    seq = sorted(data)
    return dict(
        n=len(seq),
        p50=round(median(seq), 3),
        p95=round(seq[ceil(len(seq) * 0.95) - 1], 3),
    )


def analyze(name):
    study = read(FOLDER / "study.json")
    archive = FOLDER / "episodes.jsonl.xz"
    path = FOLDER / "outcomes.json"
    outcomes = read(path)["results"][name]
    if sha256(archive.read_bytes()).hexdigest() != study["sha256"]:
        raise ValueError("Different evidence file")
    with lzma.open(archive, "rb") as f:
        for tag in study["groups"]:
            raw = f.readline()
            if name == tag:
                break
        else:
            raise ValueError("No such batch")
    label, lock, _, episodes, *_ = json.loads(raw)
    if (
        label != name
        or lock["protocol"]["adapter"] != "AgentPulse"
        or len(episodes) != 50
    ):
        raise ValueError("Need a completed 50-layout pulse batch")
    totals = Counter()
    clocks = []
    decisions = []
    first = []
    status = Counter()
    plans = Counter()
    requests = set()
    notes = []
    for i, (rows, r) in enumerate(zip(episodes, outcomes["rows"], strict=True)):
        if r["layout"] != i or r["dev"] or rows[0]["instruction"] != r["instruction"]:
            raise ValueError("Unexpected development or layout order")
        ev = [e for row in rows for e in row["events"]]
        response = ev[0]["response"]
        if ev[0]["event"] != "keys" or response["text"] != r["program"]:
            raise ValueError("Program changed")
        plans[r["program"]] += 1
        requests.add(r["instruction"])
        cadence = Counter(e["event"] for e in ev)
        if r["presses"] != cadence["bottom"] or r["released"] != cadence["released"]:
            raise ValueError("Different measured strokes")
        for k in (
            "native",
            "claim",
            "ordered",
            "presses",
            "loaded",
            "released",
            "seen_releases",
            "restored",
            "steps",
        ):
            totals[k] += r[k]
        timestamps = rows[-1]["decided"] - rows[0]["started"]
        if timestamps <= 0:
            raise ValueError("Missing exposure interval")
        clocks.append(timestamps / 1e6)
        decisions.append(r["model_ms"])
        first.append((response["first"] - response["sent"]) / 1e6)
        status[r["status"]] += 1
        if not r["native"]:
            notes.append(
                dict(
                    layout=i,
                    program=r["program"],
                    ordered=r["ordered"],
                    pressed=r["presses"],
                    released=r["released"],
                    last_step=rows[-1]["phase"],
                    checked=r.get("scope"),
                    reason=r["reason"],
                    score=r["score"],
                    claimed=r["claim"],
                    input_rgb=rows[0]["images"]["cam_head"],
                    latest=ev[-1]["event"],
                )
            )
    return dict(
        group=name,
        episode_sha256=sha256(raw).hexdigest(),
        totals=dict(totals),
        layouts=len(episodes),
        unique_instructions=len(requests),
        unique_programs=len(plans),
        status=dict(status),
        failures=notes,
        wall_ms=quantiles(clocks),
        model_ms=quantiles(decisions),
        first_ms=quantiles(first),
        sum_seconds=round(sum(clocks) / 1e3, 3),
    )


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--tag", default="pulse-one-27b")
    cli.add_argument("--write", action="store_true")
    a = cli.parse_args()
    result = analyze(a.tag)
    file = FOLDER / (a.tag + "-timing.json")
    if a.write:
        store(file, result)
    if result != read(file):
        raise ValueError("Different result")
    print(result)


if __name__ == "__main__":
    main()
