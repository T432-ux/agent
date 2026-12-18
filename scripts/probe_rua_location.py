"""Pair original and corrected position statements, with shared independent readback."""

import argparse
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path

from probe_rua_terms import HERE, REPORT, check, setting, digest, read, checkpoint
from report_rua_crossing import adjudicate
from report_rua_stage6 import ledger
from rua_crossing.protocol import sources
from rua_facts.planner import answer
from rua_location.prompts import cases
from rua_location.reading import in_motion, revised_veto
from rua_sighting.readback import agree, operation
from rua_transit.readback import underway
from rua_uncover.protocol import source_tree


def protocol():
    local = (
        sources()
        | source_tree(HERE / "rua_location")
        | source_tree(HERE / "rua_phrasing")
    )
    for name in (
        "probe_rua_location.py",
        "probe_rua_timeline.py",
        "probe_rua_terms.py",
        "report_rua_crossing.py",
    ):
        local["scripts/" + name] = sha256((HERE / name).read_bytes()).hexdigest()
    items = list(cases())
    assert len(items) == len(set(r[1] for r in items)) == 55
    return dict(
        schema="rua-language-in-transit-1",
        deployment=checkpoint.spec("27b"),
        placement=setting(),
        cases=items,
        sources=local,
        design="Original and corrected position for the first request, alternating order by case index. One identical independent final-state answer. No images, transport to a controller, or physical execution. Assume the separate holding gate would have passed.",
    )


def contrast(index, item, record=None):
    tag, words, scope, press = item
    labels = ["original", "current"]
    if index % 2:
        labels.reverse()
    builders = dict(original=operation, current=in_motion, final=underway)
    answers = {}
    previous = 0
    for key in labels + ["final"]:
        query = builders[key](words, "27b")
        entry = answer(query, "27b", record[key] if record is not None else None)
        assert previous <= entry["sent"]
        previous = entry["end"]
        answers[key] = entry
    if record is not None:
        assert answers == record
    target = None if scope == "reject" else dict(scope=scope, press=press == "end")
    outcome = dict(
        case=index,
        cohort=tag,
        words=words,
        goal=scope,
        tap=press,
        order="|".join(labels),
        source=answers["original"]["text"],
        corrected=answers["current"]["text"],
        site=answers["final"]["text"],
    )
    for label in labels:
        pair = dict(
            operation=answers[label],
            final=answers["final"],
            visual=dict(text="held"),
        )
        outcome[label + "_agreement"] = adjudicate(pair)
        for name, judge in (("prior", agree), ("local", revised_veto)):
            value = judge(pair, words)
            key = label + "_" + name
            outcome[key + "_choice"] = (
                value["scope"] + ("/end" if value["press"] else "/off")
                if value
                else "stop"
            )
            outcome[key] = (
                "declined"
                if target is None and value is None
                else "allowed"
                if target is None
                else "correct"
                if value == target
                else "stopped"
                if value is None
                else "wrong"
            )
    return answers, outcome


def run(flags):
    spec = protocol()
    stamp = digest(spec)
    print("Registration", stamp, flush=True)
    if flags.register:
        return
    assert stamp in (REPORT / "PLAN.md").read_text()
    out = REPORT / "location-probe"
    journal = out / "answers.jsonl"
    if flags.generate or flags.resume:
        server = Path(os.environ["RUA_SERVER"])
        checkpoint.verify("27b", server)
        status = check(server)
        assert status["setting"] == setting()
        if flags.generate:
            out.mkdir()
            (out / "protocol.json").write_text(
                json.dumps(spec, ensure_ascii=False) + "\n"
            )
            (out / "study.json").write_text(json.dumps(status) + "\n")
            journal.touch(exist_ok=False)
    assert digest(read(out / "protocol.json")) == stamp
    assert read(out / "study.json")["setting"] == setting()
    prefix = journal.read_bytes()
    assert not prefix or prefix.endswith(b"\n")
    entries = list(map(json.loads, prefix.splitlines()))
    assert len(entries) <= len(spec["cases"])
    rows = []
    for i, case in enumerate(spec["cases"]):
        exists = i < len(entries)
        if not exists and not (flags.generate or flags.resume):
            raise ValueError("Missing receipt in offline mode")
        saved, result = contrast(i, case, entries[i] if exists else None)
        if not exists:
            with journal.open("a") as handle:
                print(json.dumps(saved, allow_nan=False), file=handle)
        rows.append(result)
        print(
            i,
            result["cohort"],
            result["original_prior"],
            result["current_local"],
            flush=True,
        )
    assert journal.read_bytes().startswith(prefix)
    ledger("location.csv", rows, flags.generate or flags.resume)
    for label in ("original_prior", "current_prior", "original_local", "current_local"):
        print(label, dict(Counter(r[label] for r in rows)))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    for option in ("--register", "--generate", "--resume"):
        mode.add_argument(option, action="store_true")
    run(parser.parse_args())
