"""Inject user changes after real recorded approach prefixes, without rendering or motion."""

import argparse
from collections import Counter
from hashlib import sha256
import json
import lzma
from pathlib import Path
from types import SimpleNamespace
from tempfile import TemporaryDirectory

import numpy as np

from rua_dialog.AgentDialog.stimulus import STOP, SWITCH, present
from rua_dialog.supervisor import Supervisor, hold
from verify_rua_dojo import REPORT, ARCHIVE, check_episode, read

BATCHES = ("ordered27-a-joined", "ordered4-local")
CHANGES = ("cancel", "pause", "replace", "brake", "late")
DEFAULT = REPORT / "dialog" / "prefix.json"


def intercept(rows, method, at):
    initial = rows[0]["instruction"]
    words = {
        "cancel": STOP,
        "pause": "请暂停动作，不要松手。",
        "brake": "Use the other object.",
        "replace": present(initial, "opposite", 0),
        "late": "Change the order.",
    }[method]
    child = SimpleNamespace(terminal=None, phase="initial", t=0)

    def step(obs):
        assert child.t < at and obs["instruction"] == initial
        record = rows[child.t]
        child.t += 1
        child.phase = record["phase"]
        return record["action"]

    child.step = step
    with TemporaryDirectory() as tmp:
        test = Supervisor(
            "probe",
            Path(tmp),
            "brake" if method == "brake" else "refresh",
            factory=lambda *_: child,
        )
        log = []
        test.record = log.append
        for t, r in enumerate(rows[: at + 1]):
            act = test.step(
                dict(
                    state=r["state"],
                    vision={},
                    instruction=words if t == at else initial,
                )
            )
            if t < at:
                assert act == r["action"]
        entry = log[-1]
        if act is not None:
            assert (
                method == "replace"
                and entry["event"] == "freeze"
                and test.child is None
            )
            expected = hold(rows[at]["state"])
            assert set(act) == set(expected)
            assert all(np.array_equal(v, expected[k]) for k, v in act.items())
        else:
            assert test.terminal == "stopped" and entry["event"] == "stop"
        assert child.t == at
        return entry.get("reason", entry["event"])


def analyze(report):
    path = report / ARCHIVE
    assert (
        sha256(path.read_bytes()).hexdigest() == read(report / "study.json")["sha256"]
    )
    groups = {}
    with lzma.open(path, "rt") as f:
        for line in f:
            name, plan, official, episodes, *_ = json.loads(line)
            if name not in BATCHES:
                continue
            assert len(episodes) == 50
            records = []
            for i, rows in enumerate(episodes):
                if isinstance(rows, dict) or len(rows) <= SWITCH:
                    continue
                check_episode(rows)
                trials = {k: intercept(rows, k, SWITCH) for k in CHANGES[:-1]}
                after = next(
                    (t + 1 for t, r in enumerate(rows[:-1]) if r["phase"] == "close"),
                    None,
                )
                if after:
                    trials["late"] = intercept(rows, "late", after)
                records.append(
                    dict(
                        index=i,
                        phase=rows[SWITCH - 1]["phase"],
                        after=after,
                        results=trials,
                    )
                )
            counters = {
                k: dict(Counter(r["results"][k] for r in records if k in r["results"]))
                for k in CHANGES
            }
            groups[name] = dict(n=len(records), summary=counters, episodes=records)
    assert set(groups) == set(BATCHES)
    return groups


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--output", type=Path, default=DEFAULT)
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()
    if not __debug__:
        ap.error("Need assertions enabled")
    results = analyze(a.report)
    if a.write:
        a.output.parent.mkdir(exist_ok=True, parents=True)
        with a.output.open("x") as out:
            json.dump(results, out, ensure_ascii=False, indent=2)
            out.write("\n")
    assert results == read(a.output)
    for k, r in results.items():
        print(k, r["n"], r["summary"])


if __name__ == "__main__":
    main()
