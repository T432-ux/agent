"""Append to a cut-off batch only after an offline replay of the existing prefix."""

from argparse import Namespace
from collections import defaultdict
from pathlib import Path
import json
import os

from probe_rua_contract import (
    EXTRA,
    REPORT,
    check,
    checkpoint,
    decide,
    digest,
    mark,
    read,
    run,
    survey,
)


def resume():
    if not __debug__:
        raise ValueError("Use assertions")
    report = REPORT / "contract-probe"
    spec = read(report / "protocol.json")
    assert digest(spec) in (REPORT / "PLAN.md").read_text()
    source, rgb, board, _ = survey()
    cases = source["cases"] + list(EXTRA)
    assert [list(x) for x in cases] == spec["cases"]
    for file, expected in spec["sources"].items():
        from hashlib import sha256

        assert (
            sha256(
                (Path(__file__).resolve().parents[1] / file).read_bytes()
            ).hexdigest()
            == expected
        )
    history = REPORT / "terms-probe/answers.jsonl"
    assert sha256(history.read_bytes()).hexdigest() == spec["prefix"]
    earlier = list(map(json.loads, history.read_text().splitlines()[:46]))
    file = report / "answers.jsonl"
    original = file.read_bytes()
    entries = list(map(json.loads, original.splitlines()))
    assert original.endswith(b"\n") and 0 < len(entries) < len(cases)
    server = Path(os.environ["RUA_SERVER"])
    checkpoint.verify("27b", server)
    status = check(server)
    assert status["setting"] == spec["placement"]
    print("Verified deployment. Retaining", len(entries), "answers", flush=True)
    for j, (text, motion, mode) in enumerate(cases):
        old = earlier[j]["replies"] if j < len(earlier) else {}
        log = (
            entries[j]["replies"]
            if j < len(entries)
            else defaultdict(lambda: None, old)
        )
        plan, record = decide(rgb, board, text, "27b", log=log)
        assert all(record[k] == r for k, r in old.items())
        row = dict(
            case=j,
            prior=len(old),
            replies=record,
            program=plan.receipt() if plan else None,
            result=mark(motion, mode, plan),
        )
        if j < len(entries):
            assert row == entries[j]
        else:
            with file.open("a") as out:
                print(json.dumps(row, allow_nan=False, ensure_ascii=False), file=out)
            print(j, row["result"], flush=True)
    assert file.read_bytes().startswith(original)
    run(Namespace(generate=False, register=False))


if __name__ == "__main__":
    resume()
