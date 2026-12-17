"""Compare complete-operation proposals on archived public instructions and images.

No physics steps are taken, and no selection is a completed physical task.
"""

import argparse
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import random
import re
from time import monotonic_ns

from rua_dojo_words import setup, image
from rua_kit_cache.placement import live, placement
from rua_request.questions import MAIN, questions
from rua_revision.checkpoint import spec, verify
from rua_runs import begin, restarts, store
from verify_rua_stream import ROOT, read, digest, stats

REPORT = MAIN / "panel" / "request"
MODES = ("panel", "intent", "text")
KEY = 1631467

if not __debug__:
    raise RuntimeError("Enable assertions")


def sha(value):
    return sha256(
        json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def sources():
    items = [
        "probe_rua_request.py",
        "rua_request/menu.py",
        "rua_request/questions.py",
        "rua_panel/menu.py",
        "rua_revision/checkpoint.py",
        "rua_kit_cache/placement.py",
        "rua_stream/decide.py",
        "rua_transfer/serve_models.py",
        "rua_dojo_words.py",
        "rua_runs.py",
    ]
    return {k: sha256((ROOT / "scripts" / k).read_bytes()).hexdigest() for k in items}


def schedule():
    indices = list(range(len(questions())))
    rng = random.Random(KEY)
    rng.shuffle(indices)
    order = []
    for offset, i in enumerate(indices):
        for j in range(len(MODES)):
            order.append([i, MODES[(offset + j) % len(MODES)]])
    return order


def meta():
    return dict(
        sources=sources(),
        model=spec("27b"),
        placement=placement(18),
        seed=KEY,
        order=schedule(),
        cases=questions(),
    )


def prepare(local, cases):
    from rua_request.menu import packet

    images = {}
    entries = []
    for case in cases:
        key = (case["name"], case["index"])
        if key not in images:
            images[key] = image(local / key[0], key[1])
        first, rgb = images[key]
        if case["group"] == "ordinary":
            assert first["instruction"] == case["words"]
        requests = {}
        ref = None
        for mode in MODES:
            payload, photo = packet(rgb, case["words"], "27b", mode)
            requests[mode] = dict(body=sha(payload), image=photo)
            if mode == "panel":
                ref = payload
            elif mode == "intent":
                assert ref["messages"][1] == payload["messages"][1]
                ref = payload
            else:
                # Prove removal of the overview is the sole packet difference.
                assert ref["messages"][1]["content"].pop(0)["type"] == "image_url"
                assert ref == payload and photo is None
        entries.append(dict(raw=first["images"]["cam_head"], requests=requests))
    return images, entries


def identity(path, local=None):
    plan = read(path)
    assert plan["design"] == meta()
    assert plan["digest"] == digest([plan["when"], plan["design"], plan["inputs"]])
    assert len(plan["inputs"]) == len(plan["design"]["cases"])
    for inputs in plan["inputs"]:
        p = inputs["requests"]
        assert re.fullmatch(r"[0-9a-f]{64}", inputs["raw"])
        assert (
            p["panel"]["image"] == p["intent"]["image"] and p["text"]["image"] is None
        )
        assert len({x["body"] for x in p.values()}) == 3
    images = None
    if local:
        setup()
        images, checks = prepare(local, plan["design"]["cases"])
        assert plan["inputs"] == checks
    return plan, images


def execute(plan, images, server, folder, resume):
    from rua_request.menu import packet
    from rua_panel.menu import answer

    assert verify("27b", server) == plan["design"]["model"]
    assert live(server) == plan["design"]["placement"]
    design = plan["design"]
    manifest = dict(study=plan["digest"], cases=design["order"])
    start = begin(folder, manifest, resume)
    for t, (index, mode) in enumerate(design["order"]):
        if t < start:
            continue
        case = design["cases"][index]
        rgb = images[case["name"], case["index"]][1]
        root = folder / f"{t:03d}"
        root.mkdir()
        stamp = monotonic_ns()
        request = packet(rgb, case["words"], "27b", mode)
        ready = monotonic_ns()
        assert sha(request[0]) == plan["inputs"][index]["requests"][mode]["body"]
        response = answer(request, "27b")
        item = dict(index=index, mode=mode, build=ready - stamp, response=response)
        audit(plan, t, item)
        store(root / "record.json", item)
        if t % 12 == 11:
            print(t + 1, len(design["order"]), flush=True)
    assert live(server) == plan["design"]["placement"]


def audit(plan, t, row):
    i, m = plan["design"]["order"][t]
    assert [row["index"], row["mode"]] == [i, m]
    assert type(row["build"]) is int and 0 < row["build"]
    q = row["response"]
    p = plan["inputs"][i]["requests"][m]
    assert q["request_sha256"] == p["body"] and q["image_sha256"] == p["image"]
    assert q["sent"] <= q["first"] <= q["end"] and q["sent"] < q["end"]
    assert 1 <= q["output_tokens"] <= 4 and q["input_tokens"] > 0
    assert q["text"] in set("HSPKX")


def score(plan, rows):
    groups = {}
    seen = set()
    assert len(rows) == len(plan["design"]["order"])
    previous = 0
    for t, row in enumerate(rows):
        audit(plan, t, row)
        i, m = row["index"], row["mode"]
        assert (i, m) not in seen and row["response"]["sent"] > previous
        seen.add((i, m))
        previous = row["response"]["end"]
        origin = plan["design"]["cases"][i]
        groups.setdefault(origin["group"], {}).setdefault(m, []).append(
            (origin, row["response"], row["build"])
        )

    def describe(group):
        matrix = Counter(a["expected"] + "-" + b["text"] for a, b, _ in group)
        return dict(
            n=len(group),
            correct=sum(a["expected"] == b["text"] for a, b, c in group),
            supported=sum(a["expected"] != "X" for a, b, c in group),
            missed=sum(a["expected"] != "X" and b["text"] == "X" for a, b, c in group),
            wrong_tool=sum(
                a["expected"] != "X" and b["text"] not in ("X", a["expected"])
                for a, b, c in group
            ),
            overreach=sum(
                a["expected"] == "X" and b["text"] != "X" for a, b, c in group
            ),
            matrix=dict(matrix),
            build_ms=stats(c / 1e6 for a, b, c in group),
            request_ms=stats((b["end"] - b["sent"]) / 1e6 for a, b, c in group),
            input_tokens=stats(b["input_tokens"] for a, b, c in group),
        )

    return {
        name: {mode: describe(group[mode]) for mode in MODES}
        for name, group in groups.items()
    }


def report(plan, folder):
    order = plan["design"]["order"]
    assert read(folder / "manifest.json") == dict(study=plan["digest"], cases=order)
    rows = [read(folder / f"{t:03d}" / "record.json") for t in range(len(order))]
    return dict(
        study=plan["digest"],
        resumed=restarts(folder),
        rows=rows,
        summary=score(plan, rows),
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--local", type=Path)
    ap.add_argument("--server", type=Path)
    ap.add_argument("--raw", type=Path)
    ap.add_argument("--sign", action="store_true")
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--pack", action="store_true")
    a = ap.parse_args()
    file = a.report / "protocol.json"
    if a.sign:
        if not a.local or a.server or a.raw or a.pack or a.resume:
            ap.error("Register observations alone before generating replies")
        setup()
        stamp = datetime.now(timezone.utc).isoformat()
        design = meta()
        _, inputs = prepare(a.local, design["cases"])
        store(
            file,
            dict(
                when=stamp,
                design=design,
                inputs=inputs,
                digest=digest([stamp, design, inputs]),
            ),
        )
    plan, images = identity(file, a.local)
    if a.sign:
        print(plan["digest"], len(plan["inputs"]), len(plan["design"]["order"]))
        return
    if a.server:
        if not a.local or not a.raw:
            ap.error("Need public source frames and a run directory")
        execute(plan, images, a.server, a.raw, a.resume)
    output = a.report / "responses.json"
    if a.pack:
        if not a.raw:
            ap.error("Need completed responses")
        store(output, report(plan, a.raw))
    result = read(output)
    assert result["study"] == plan["digest"]
    assert result["summary"] == score(plan, result["rows"])
    if a.raw:
        assert report(plan, a.raw) == result
    for group, part in result["summary"].items():
        print(
            group,
            {
                k: [v["correct"], v["n"], v["overreach"], v["request_ms"]["p50"]]
                for k, v in part.items()
            },
        )


if __name__ == "__main__":
    main()
