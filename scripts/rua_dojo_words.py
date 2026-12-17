"""Same-image language interventions on recorded RoboDojo head RGB.

These are decision diagnostics, never simulated rollouts or benchmark scores.
Only a public image and the current user message enter the unmodified policy.
"""

import argparse
from collections import deque
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import random
import sys

from rua_dojo.protocol import ROOT, read, digest, files
from rua_revision import checkpoint
from verify_rua_dojo import colour_order
from verify_rua_stream import stats

FAMILIES = ("forward", "reverse", "hold", "cancel")
REPORT = ROOT / "docs/agent-rua/dojo/words"


def save(path, value):
    with path.open("x", encoding="utf8") as f:
        json.dump(value, f, indent=2, ensure_ascii=False, allow_nan=False)
        f.write("\n")


def suite(original, slot):
    """The order pair changes exactly one direction phrase."""
    answer = colour_order(original, [])
    if not answer or original.count("from bottom to top") != 1:
        raise ValueError("Expected an explicit order instruction")
    labels = answer["wanted"]
    if len(set(labels)) != len(labels) or len(labels) < 2:
        raise ValueError("Expected a list of unique colours")
    which = labels[slot % len(labels)]
    line = ", ".join(labels)
    return {
        "forward": (original, ["T", *labels]),
        "reverse": (
            original.replace("from bottom to top", "from top to bottom"),
            ["T", *labels[::-1]],
        ),
        "hold": (
            f"The blocks are {line}. Lift only the {which} one and keep holding it.",
            ["H", which],
        ),
        "cancel": (
            f"Cancel the plan to stack {line}. Do not move any of the blocks.",
            ["X"],
        ),
    }


def setup():
    sys.path[:0] = [
        str(ROOT / d) for d in ("src", "scripts/rua_stream", "scripts/rua_transfer")
    ]
    import cv2

    cv2.setNumThreads(1)


def image(source, slot):
    import numpy as np

    folder = source / f"{slot:03d}"
    with (folder / "policy.jsonl").open("rb") as f:
        first = json.loads(f.readline())
    with np.load(folder / "rgb-0000.npz", allow_pickle=False) as bundle:
        rgb = bundle["cam_head"]
    assert first["tick"] == 0 and rgb.shape == (480, 640, 3) and rgb.dtype == np.uint8
    assert sha256(rgb.tobytes()).hexdigest() == first["images"]["cam_head"]
    return first, rgb


def version():
    return dict(
        implementation=sha256(Path(__file__).read_bytes()).hexdigest(),
        sources=files("AgentFeedback"),
        endpoints={m: checkpoint.spec(m) for m in checkpoint.PROFILES},
        order_seed=184607,
        families=list(FAMILIES),
        criterion="Use only the final accepted operation and ordered measured swatches. Both opposite directions must match on the same frame. Report cancel proposals and released commands separately. Do not count a local stop as an explicit model abstention.",
    )


def plan(source):
    from rua_dojo_follow.photometry import detect, highlights
    from rua_dojo.readout import swatch

    lock = read(source / "protocol.json")
    p = lock["protocol"]
    assert p["task"] == "stack_blocks_by_language" and p["seed"] == 0
    assert len(p["layouts"]) == len(set(p["layouts"])) == 50
    assert p["development_ids"] == list(range(5))
    rows = []
    for i, layout in enumerate(p["layouts"]):
        first, rgb = image(source, i)
        objects = detect(highlights(rgb))
        tasks = suite(first["instruction"], i)
        rows.append(
            dict(
                layout=layout,
                image=first["images"]["cam_head"],
                items=digest({k: v.dump() for k, v in objects.items()}),
                observed={k: swatch(v.hue) for k, v in objects.items()},
                tasks={k: list(v) for k, v in tasks.items()},
            )
        )
    v = version()
    order = [[i, kind] for i in range(len(rows)) for kind in FAMILIES]
    random.Random(v["order_seed"]).shuffle(order)
    return dict(source=digest(lock), version=v, rows=rows, order=order)


def decision(rgb, items, words, release, recorded=None):
    from rua_dojo.arm import Blocked
    from rua_dojo.intent import parse
    from rua_dojo.readout import swatch
    from rua_dojo_follow.agent import Controller
    from rua_dojo_follow.controls import packet
    from rua_stream.decide import complete

    calls = []
    old = deque(recorded or [])

    def dispatch(frame, candidates, text, profile, stage="menu"):
        body, photo = packet(frame, candidates, text, profile, stage)
        request = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        response = complete(body, profile) if recorded is None else old.popleft()
        assert sha256(request).hexdigest() == response["request_sha256"]
        assert response["sent"] <= response["first"] <= response["end"]
        if calls:
            assert calls[-1]["end"] <= response["sent"]
        assert 0 < response["output_tokens"] <= body["max_tokens"]
        reply = {"image_sha256": photo, **response}
        assert reply["image_sha256"] == photo
        calls.append(reply)
        return reply

    def name(cmd):
        return [cmd.operator, *(swatch(items[k].hue) for k in cmd.refs)]

    agent = Controller(
        release,
        None,
        decide=dispatch,
        reconsider=lambda *a: dispatch(*a, stage="review"),
    )
    agent.instruction = words
    reason = None
    try:
        accepted = name(agent.program(rgb, items))
    except Blocked as err:
        accepted = ["X"]
        reason = str(err)
    assert not old and len(calls) <= 2
    try:
        direct = name(parse(calls[0]["text"], items)) if calls else None
    except Blocked:
        direct = ["X"] if calls[0]["text"] == "X" else None
    return dict(calls=calls, first=direct, accepted=accepted, reason=reason)


def summarize(p, rows, subset):
    table = {}
    for offset, r in enumerate(rows):
        i, kind = p["order"][offset]
        assert [i, kind] == [r["index"], r["kind"]]
        if i not in subset:
            continue
        assert (i, kind) not in table
        _, target = p["rows"][i]["tasks"][kind]
        table[i, kind] = {k: r[k] == target for k in ("first", "accepted")} | dict(
            calls=len(r["calls"]),
            elapsed_ms=(r["calls"][-1]["end"] - r["calls"][0]["sent"]) / 1e6
            if r["calls"]
            else None,
            proposed=r["first"] not in (None, ["X"]),
            released=r["accepted"] != ["X"],
            model_x=bool(r["calls"] and r["calls"][-1]["text"] == "X"),
        )
    assert len(table) == len(subset) * len(FAMILIES)

    def group(group_rows):
        return {
            k: sum(r[k] for r in group_rows)
            for k in ("first", "accepted", "calls", "proposed", "released", "model_x")
        } | dict(ms=stats(r["elapsed_ms"] for r in group_rows))

    return dict(
        frames=len(subset),
        cases={kind: group([table[i, kind] for i in subset]) for kind in FAMILIES},
        paired={
            k: sum(
                all(table[i, kind][k] for kind in ("forward", "reverse"))
                for i in subset
            )
            for k in ("first", "accepted")
        },
        all_four=sum(all(table[i, k]["accepted"] for k in FAMILIES) for i in subset),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, default=REPORT)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--model", choices=checkpoint.PROFILES)
    parser.add_argument("--register", action="store_true")
    parser.add_argument("--server", type=Path)
    parser.add_argument("--resume", action="store_true")
    a = parser.parse_args()
    if not __debug__:
        parser.error("Cannot disable verification")
    if a.source:
        setup()
    if a.register:
        if not a.source or a.server or a.model:
            parser.error("Registration needs source only")
        p = plan(a.source)
        a.report.mkdir(parents=True, exist_ok=False)
        save(
            a.report / "protocol.json",
            dict(when=datetime.now(timezone.utc).isoformat(), plan=p),
        )
        print("Registered", len(p["order"]), digest(p))
        return
    if not a.model or (a.server and not a.source):
        parser.error("Need a model and, for inference, a source")
    lock = read(a.report / "protocol.json")
    p = lock["plan"]
    assert p["version"] == version()
    if a.source:
        assert plan(a.source) == p
    if a.server:
        assert (
            checkpoint.verify(a.model, a.server) == p["version"]["endpoints"][a.model]
        )
    file = a.report / f"{a.model}.jsonl"
    rows = []
    if file.exists():
        if a.server and not a.resume:
            raise FileExistsError(file)
        rows = [json.loads(s) for s in file.read_bytes().splitlines()]
    assert len(rows) <= len(p["order"])
    if not a.server:
        assert len(rows) == len(p["order"])
    pictures = {}
    for pos, (i, kind) in enumerate(p["order"]):
        row = p["rows"][i]
        words = row["tasks"][kind][0]
        key = dict(index=i, kind=kind, model=a.model, registration=digest(lock))
        if pos < len(rows):
            assert all(rows[pos][k] == v for k, v in key.items())
        if a.source:
            from rua_dojo_follow.photometry import detect, highlights

            if i not in pictures:
                rgb = image(a.source, i)[1]
                pictures[i] = rgb, detect(highlights(rgb))
            rgb, objects = pictures[i]
            data = decision(
                rgb,
                objects,
                words,
                a.model,
                rows[pos]["calls"] if pos < len(rows) else None,
            )
            if pos < len(rows):
                assert rows[pos] == key | data
            else:
                assert a.server
                with file.open("a") as f:
                    f.write(
                        json.dumps(key | data, allow_nan=False, ensure_ascii=False)
                        + "\n"
                    )
                rows.append(key | data)
    stats_out = dict(
        registered=digest(lock),
        records=sha256(file.read_bytes()).hexdigest(),
        dev=summarize(p, rows, range(5)),
        earlier=summarize(p, rows, range(5, 50)),
    )
    dest = a.report / f"summary-{a.model}.json"
    if a.server:
        save(dest, stats_out)
    assert read(dest) == stats_out
    print(a.model, stats_out["earlier"])


if __name__ == "__main__":
    main()
