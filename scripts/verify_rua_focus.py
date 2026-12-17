"""Audit pre-action vetoes on the full denominator. Never infer a new physical result."""

import argparse
from collections import Counter
from datetime import datetime
from hashlib import sha256
import json
import lzma
import math
from pathlib import Path
import random
import re
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from rua_focus import experiment as job
from rua_pairs import matched
from rua_palette.controls import candidates
from rua_runs import restarts, store
import verify_rua_affordance as base
from verify_rua_transfer import ROOT, read, digest, fingerprint

SOURCE = base.REPORT / "palette"
REPORT = SOURCE / "focus"
ARCHIVE = "reviews.jsonl.xz"
if not __debug__:
    raise RuntimeError("Assertions required")


def select(episode):
    public = episode[0]
    moves = [q for q in public.get("program", []) if q[0] in "GILRP"]
    if len(moves) != 1:
        return None
    q = moves[0]
    initial = public["initial"]
    items = {k: SimpleNamespace(**v) for k, v in initial["items"].items()}
    options = candidates(items, initial["table"])
    menu = {"G": "place", "I": "inside", "L": "left", "R": "right", "P": "push"}
    possible = options[menu[q[0]]][0]
    assert q[1] in possible
    f = items[q[1]]
    order = sorted(
        (int(items[k].form != f.form), math.dist(items[k].xy, f.xy), k)
        for k in possible
        if k not in q[1:]
    )
    return dict(action=q, source=q[1], other=order[0][2] if order else None)


def schedule(proposals):
    cases = []
    for i, p in enumerate(proposals):
        if p:
            for k in ("whole", "detail", "foil"):
                if k == "foil" and not p["other"]:
                    continue
                cases.append(
                    dict(i=i, style=k, key=p["other"] if k == "foil" else p["source"])
                )
    random.Random(103755).shuffle(cases)
    return cases


def tradeoff(rows, decisions):
    # No action is replayed after a veto. These are removed observed outcomes.
    out = dict(
        n=len(rows),
        reviewed=len(decisions),
        answers=dict(Counter(q for q in decisions.values())),
    )
    assert set(decisions) <= set(range(len(rows))) and all(
        v in ("Y", "N", "X") for v in decisions.values()
    )
    for name, block in (("negative", {"N"}), ("require_yes", {"N", "X"})):
        veto = {i for i, v in decisions.items() if v in block}
        table = dict(
            veto=len(veto),
            ids=sorted(veto),
            motion=sum(rows[i]["first_action_ms"] is not None for i in veto),
        )
        for k in ("native", "complete", "false_confirmation", "wrong_motion"):
            val = {i: r[k] for i, r in enumerate(rows)}
            table[k] = dict(
                total=sum(val.values()),
                reviewed=sum(val[i] for i in decisions),
                removed=sum(val[i] for i in veto),
                kept=sum(y for i, y in val.items() if i not in veto),
            )
        out[name] = table
    return out


def aggregate(rows, answers, times):
    output = {style: tradeoff(rows, answers[style]) for style in ("whole", "detail")}
    output["milliseconds"] = {k: base.stats(v) for k, v in times.items()}
    output["foil_answers"] = dict(Counter(answers["foil"].values()))
    output["foil_pairs"] = {}
    for name, include in (
        ("all", lambda r: True),
        ("completed", lambda r: r["complete"]),
    ):
        ids = [i for i in answers["foil"] if include(rows[i])]
        output["foil_pairs"][name] = (
            matched(
                *({i: answers[k][i] == "Y" for i in ids} for k in ("foil", "detail"))
            )
            if ids
            else None
        )
    output["change"] = {}
    for key in ("complete", "false_confirmation", "wrong_motion"):
        ids = [i for i in answers["detail"] if rows[i][key]]
        output["change"][key] = (
            matched(
                *({i: answers[k][i] == "Y" for i in ids} for k in ("whole", "detail"))
            )
            if ids
            else None
        )
    return output


def restore(folder, actor, t, i):
    if folder:
        return job.camera(folder / actor / f"{i:03}")
    import suite

    with TemporaryDirectory() as temp, suite.trial(Path(temp), t) as arm:
        return arm.photo("initial")


def inspect(blob, actor, episodes, rows, sensors=None, simulate=False):
    key, m, answers = blob
    v = m["version"]
    name = v["actor"]
    assert key == v["model"] + "-" + name and digest(actor) == m["actor"]
    assert v == job.design(v["model"], name)
    proposals = [select(x) for x in episodes]
    assert proposals == m["proposals"] and m["cases"] == schedule(proposals)
    decisions = {style: {} for style in job.STYLE}
    times = {style: [] for style in job.STYLE}
    by_case = {}
    for c, r in zip(m["cases"], answers, strict=True):
        i, style = c["i"], c["style"]
        reply = r["answer"]
        assert reply["text"] in ("Y", "N", "X") and 0 < reply["output_tokens"] <= 4
        assert (
            reply["input_tokens"] > 0
            and reply["sent"] <= reply["first"] <= reply["end"]
        )
        assert re.fullmatch("[a-f0-9]{64}", reply["request_sha256"])
        signals = r["signals"]
        assert signals["frame"] == episodes[i][1]["frames"][0]["fingerprint"]
        assert len(signals["point"]) == 2 and all(
            type(n) is int and 0 <= n < 1344 for n in signals["point"]
        )
        assert re.fullmatch("[a-f0-9]{64}", signals["panel"])
        by_case.setdefault(i, {})[style] = (c, r)
        decisions[style][i] = reply["text"]
        times[style].append(base.ms(reply["end"] - reply["sent"]))
    for i, views in by_case.items():
        assert (
            views["whole"][1]["signals"]["point"]
            == views["detail"][1]["signals"]["point"]
        )
        if sensors or simulate:
            frame = restore(None if simulate else sensors, name, actor["tasks"][i], i)
            for c, r in views.values():
                body, proof = job.packet(frame, episodes[i][0], c)
                assert proof == r["signals"]
                request = json.dumps(
                    body, ensure_ascii=False, separators=(",", ":")
                ).encode()
                assert sha256(request).hexdigest() == r["answer"]["request_sha256"]
    return dict(
        outcomes=aggregate(rows, decisions, times),
        cases=[
            dict(
                i=i,
                index=rows[i]["index"],
                answers={k: z[1]["answer"]["text"] for k, z in views.items()},
            )
            for i, views in sorted(by_case.items())
        ],
    )


def pack(d, study, raw):
    out = d / ARCHIVE
    with lzma.open(out, "xt", encoding="utf8", preset=3) as f:
        for name in study["batches"]:
            assert re.fullmatch("[a-z0-9-]+", name)
            path = raw / name
            assert restarts(path) == study["restarts"].get(name, [])
            m = read(path / "manifest.json")
            rs = [
                read(path / f"{i:03}" / "record.json") for i in range(len(m["cases"]))
            ]
            line = json.dumps(
                [name, m, rs],
                ensure_ascii=False,
                allow_nan=False,
                separators=(",", ":"),
            )
            assert "/home/" not in line
            f.write(line + "\n")
    out.with_suffix(".xz.sha256").write_text(f"{fingerprint(out)}  {out.name}\n")


def verify(d, study, source, sensors=None, simulate=()):
    assert study["schema"] == "rua-focus-1"
    reg = read(d / "protocol.json")
    assert (
        datetime.fromisoformat(reg["when"]).tzinfo
        and digest(reg) == study["registered"]
    )
    names = study["batches"]
    assert names and len(names) == len(set(names)) and set(simulate) <= set(names)
    assert set(study["restarts"]) <= set(names)
    if sensors or simulate:
        sys.path.insert(0, str(ROOT / "scripts/rua_affordance"))
        import suite

        suite.cv2.setNumThreads(1)
    archive = d / ARCHIVE
    assert archive.with_suffix(".xz.sha256").read_text().split() == [
        fingerprint(archive),
        archive.name,
    ]
    need = {}
    with lzma.open(archive, "rt", encoding="utf8") as f:
        for key in names:
            v = json.loads(f.readline())
            assert v[0] == key and v[1]["version"] == reg["groups"][key]
            base.check_restart(v[2], study["restarts"].get(key, []))
            need.setdefault(v[1]["version"]["actor"], []).append(v)
        assert not f.read(1)
    parent = read(source / "study.json")
    assert parent["schema"] == "rua-palette-1" and set(need) <= set(parent["current"])
    audit = base.review(source, parent)
    assert audit == read(source / "summary.json")
    results = {}
    with lzma.open(source / base.ARCHIVE, "rt", encoding="utf8") as f:
        for name in parent["batches"]:
            label, actor, _, episodes = json.loads(f.readline())
            assert label == name
            for item in need.get(name, []):
                rows = audit["batches"][name]["rows"]
                results[item[0]] = inspect(
                    item, actor, episodes, rows, sensors, item[0] in simulate
                )
        assert not f.read(1)
    assert set(names) == set(results)
    return dict(study=digest(study), batches=results)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--source", type=Path, default=SOURCE)
    ap.add_argument("--sensors", type=Path)
    ap.add_argument("--pack-root", type=Path)
    ap.add_argument("--simulate", nargs="*")
    a = ap.parse_args()
    study = read(a.report / "study.json")
    if a.pack_root:
        pack(a.report, study, a.pack_root)
    selected = () if a.simulate is None else a.simulate or study["batches"]
    out = verify(a.report, study, a.source, a.sensors, selected)
    if a.pack_root:
        store(a.report / "summary.json", out)
    assert out == read(a.report / "summary.json")
    for k, r in out["batches"].items():
        for mode in ("whole", "detail"):
            x = r["outcomes"][mode]
            print(
                k,
                mode,
                x["reviewed"],
                x["answers"],
                {
                    n: x["require_yes"][n]["removed"]
                    for n in ("complete", "false_confirmation", "wrong_motion")
                },
            )
