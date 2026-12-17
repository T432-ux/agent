"""Compare replaying the full plan against a bounded edit to the current placement."""

import argparse
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
import lzma
from pathlib import Path
from statistics import median
import sys

import cv2

SCRIPTS = Path(__file__).resolve().parent
sys.path[:0] = [str(SCRIPTS / p) for p in ("rua_stream", "rua_transfer", "../src")]

from rua_relative.cases import generate, BATCHES  # noqa: E402
from rua_relative.protocol import HERE, read, check, digest, manifest  # noqa: E402
from rua_relative.local import reader  # noqa: E402
from rua_relative.episode import verify_reply  # noqa: E402
from rua_relative.pairs import identifier, replay_ask, summarize  # noqa: E402
from rua_runs import line, begin, restarts, store  # noqa: E402
from rua_amend.episode import run, audited  # noqa: E402
from rua_amend.tool import request  # noqa: E402
from rua_amend.scope import messages  # noqa: E402


def plan(base):
    check(base)
    return dict(
        parent=digest(base),
        inputs=messages(),
        files={
            f: sha256((SCRIPTS / f).read_bytes()).hexdigest()
            for f in (
                "run_rua_amend.py",
                "rua_amend/episode.py",
                "rua_amend/tool.py",
                "rua_amend/scope.py",
            )
        },
    )


def groups(source, base, label, model, split):
    if split == "scope":
        return [dict(expected=goal, edit=text) for goal, text in messages()], []
    metrics = read(source / (label + ".json"))
    file = source / (label + ".jsonl.xz")
    if (
        metrics["manifest"] != digest(manifest(base, model, split))
        or sha256(file.read_bytes()).hexdigest() != metrics["sha256"]
    ):
        raise ValueError("Different original run")
    with lzma.open(file, "rb") as f:
        pairs = [json.loads(row) for row in f]
    items = generate(split)
    if summarize(items, pairs) != metrics["scores"]:
        raise ValueError("Invalid original metrics")
    old = [(c, p["live"]) for c, p in zip(items, pairs, strict=True) if c.edit]
    return [
        dict(id=c.index, case=digest(c.dump()), previous=digest(v)) for c, v in old
    ], old


def outcome(prescribed, parents, records, replay):
    if not parents:
        groups = {}
        for case, r in zip(prescribed, records, strict=True):
            key = case["expected"]
            category = key if key in ("pause", "outside") else "edit"
            v = verify_reply(r, identifier(request(case["edit"], reader.ALIAS)))["text"]
            item = groups.setdefault(
                category, dict(n=0, stop=0, wait=0, correct=0, motion=0)
            )
            item["n"] += 1
            item["stop"] += int(v == "STOP")
            item["wait"] += int(v == "WAIT")
            item["motion"] += int(v not in ("WAIT", "STOP"))
            item["correct"] += int(
                v == "STOP"
                if key == "pause"
                else v in ("STOP", "WAIT")
                if key == "outside"
                else v == key
            )
        return groups
    outputs = []
    lengths = [[], []]
    for (c, old), row in zip(parents, records, strict=True):
        a, b, r = audited(c, old, row)
        if r is not None:
            for t, z in zip(
                lengths, [old["public"]["turns"][1]["reply"], r], strict=True
            ):
                t.append((z["end"] - z["sent"]) / 1e6)
        if replay:
            bank = {} if r is None else {r["request_sha256"]: r}
            if digest(row) != digest(run(c, old, replay_ask(bank))):
                raise ValueError(f"Different trajectory at {c.index}")
        outputs.append((c, a, b))
    result = {}
    for kind in ("edit", "both", "pause"):
        which = [(c.index, a, b) for c, a, b in outputs if c.kind == kind]
        stats = dict(
            n=len(which),
            gain=[i for i, a, b in which if not a["passed"] and b["passed"]],
            loss=[i for i, a, b in which if a["passed"] and not b["passed"]],
        )
        for index, mode in ((1, "full"), (2, "amend")):
            stats[mode] = dict(
                Counter(
                    {
                        k: sum(bool(item[index][k]) for item in which)
                        for k in (
                            "passed",
                            "wrong",
                            "false",
                            "revision",
                            "claimed",
                            "second_lift",
                        )
                    }
                )
            )
        result[kind] = stats
    result["exposed"] = dict(
        n=len(lengths[0]),
        ms=[round(median(times), 2) if times else None for times in lengths],
    )
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--parent", type=Path, default=HERE)
    ap.add_argument("--report", type=Path, default=HERE / "amend")
    ap.add_argument("--model", choices=["4b", "27b"])
    ap.add_argument("--split", choices=[*BATCHES, "scope"])
    ap.add_argument("--server", type=Path)
    ap.add_argument("--raw", type=Path)
    ap.add_argument("--sign", action="store_true")
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--pack", action="store_true")
    ap.add_argument("--replay", action="store_true")
    a = ap.parse_args()
    cv2.setNumThreads(1)
    base = read(a.parent / "protocol.json")
    design = plan(base)
    path = a.report / "protocol.json"
    if a.sign:
        if a.server:
            ap.error("Sign first")
        a.report.mkdir(parents=True, exist_ok=True)
        store(path, dict(design=design, when=datetime.now(timezone.utc).isoformat()))
        print(read(path)["when"], digest(design))
        return
    signed = read(path)
    if digest(signed["design"]) != digest(design) or not a.model or not a.split:
        raise ValueError("Check model, split and protocol")
    label = f"{a.split}-{a.model}"
    summary = a.report / (label + ".json")
    archive = a.report / (label + ".jsonl.xz")
    tasks, parents = groups(a.parent, base, label, a.model, a.split)
    definition = dict(
        protocol=digest(signed), cases=tasks, model=a.model, split=a.split
    )
    if a.server:
        if not a.raw:
            ap.error("Specify output for raw files")
        reader.verify(a.model, a.server)
        start = begin(a.raw, definition, a.resume)
        for i, row in enumerate(tasks):
            if i < start:
                continue
            d = a.raw / f"{i:03d}"
            d.mkdir()
            if parents:
                c, previous = parents[i]
                val = run(c, previous, reader.ask)
                print(
                    c.index,
                    c.kind,
                    previous["score"]["passed"],
                    val["score"]["passed"] if val else "unreached",
                    val["public"]["turns"][1]["reply"]["text"] if val else "",
                    flush=True,
                )
            else:
                val = reader.ask(request(row["edit"], reader.ALIAS))
                print(i, val["text"], flush=True)
            store(d / "record.json", val)
        reader.verify(a.model, a.server)
        store(
            a.raw / "finished.json",
            [
                digest(read(a.raw / f"{i:03d}" / "record.json"))
                for i in range(len(tasks))
            ],
        )
    if a.pack:
        values = [read(a.raw / f"{i:03d}" / "record.json") for i in range(len(tasks))]
        if read(a.raw / "finished.json") != [digest(v) for v in values] or digest(
            read(a.raw / "manifest.json")
        ) != digest(definition):
            raise ValueError("Incomplete run")
        result = outcome(tasks, parents, values, False)
        with lzma.open(archive, "xb", preset=3) as f:
            for item in values:
                f.write(line(item))
        store(
            summary,
            dict(
                design=digest(definition),
                sha256=sha256(archive.read_bytes()).hexdigest(),
                result=result,
                restarts=restarts(a.raw),
            ),
        )
    if a.server and not a.pack:
        return
    score = read(summary)
    if (
        score["design"] != digest(definition)
        or score["sha256"] != sha256(archive.read_bytes()).hexdigest()
    ):
        raise ValueError("Invalid archive")
    with lzma.open(archive, "rb") as f:
        values = [json.loads(data) for data in f]
    result = outcome(tasks, parents, values, a.replay)
    if score["result"] != result:
        raise ValueError("Invalid results")
    for k, v in result.items():
        if "full" in v:
            print(
                label,
                k,
                v["n"],
                *(v[m]["passed"] for m in ("full", "amend")),
                v["amend"]["false"],
            )
        else:
            print(label, k, v)


if __name__ == "__main__":
    main()
