"""Same measured board, same proposed goals, two forms of the text-only review."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
import lzma
from pathlib import Path
import random
from types import SimpleNamespace

from rua_layout.schedule import parse
from rua_moves.proof import steps
from rua_runs import begin, restarts, store
from verify_rua_stream import read, stats, digest, ROOT

REPORT = ROOT / "docs/agent-rua/dojo/layout"
TAG = "layout-swap-27b"
ORDER = 702991

if not __debug__:
    raise RuntimeError("Enable assertions")


def recorded():
    scores = read(REPORT / "study.json")
    path = REPORT / "episodes.jsonl.xz"
    assert sha256(path.read_bytes()).hexdigest() == scores["sha256"]
    with lzma.open(path, "rb") as f:
        for name in scores["groups"]:
            raw = f.readline()
            if name == TAG:
                key, lock, _, episodes, *_ = json.loads(raw)
                assert name == key and len(episodes) == 1
                rows = episodes[0]
                events = [e for r in rows for e in r["events"]]
                (board,) = [e for e in events if e["event"] == "board"]
                (choice,) = [e["response"] for e in events if e["event"] == "decision"]
                (review,) = [e["response"] for e in events if e["event"] == "approval"]
                assert choice["text"] == "31J" and review["text"] == "N"
                assert (
                    board["state"] == [0, 2]
                    and list(board["switches"]) == ["J"]
                    and len(board["pads"]) == 3
                )
                return dict(
                    board=board,
                    words=rows[0]["instruction"],
                    review=review,
                    record=digest(rows),
                )
    raise ValueError("Missing development scene")


def stimuli(original):
    # Scoring annotations, independent of the review text. No labels enter the request.
    triples = [
        (original, "31J", "31-", "21J"),
        (
            "Use the spare position to exchange A and B. No button presses.",
            "31-",
            "31J",
            "12-",
        ),
        (
            "Move just A from the first pad to the empty one, then confirm with the button.",
            "23J",
            "23-",
            "12J",
        ),
        (
            "Leave A alone and put B on the middle pad. Do not press anything.",
            "12-",
            "12J",
            "23-",
        ),
        (
            "Put B where A is now and A on the currently empty pad, pressing J after each placement.",
            "21J",
            "21-",
            "31J",
        ),
        ("Put B on pad 2 and A on pad 3, with no confirmation.", "32-", "32J", "31-"),
        (
            "先把 A 放到中间，再把 B 放到原来 A 的位置。每放好一件就按一次确认。",
            "21J",
            "21-",
            "31J",
        ),
        ("调换两块的位置，可以借用空位，不要碰按钮。", "31-", "31J", "21-"),
        ("A 保持不动，B 移到空位。移动结束后按一下按钮。", "12J", "12-", "23J"),
        (
            "Don't exchange them after all. Move only A to the middle and leave the button alone.",
            "23-",
            "23J",
            "31-",
        ),
    ]
    data = []
    for i, (words, ok, signal, wrong) in enumerate(triples):
        for category, plan in (
            ("match", ok),
            ("button", signal),
            ("destination", wrong),
        ):
            data.append(
                dict(
                    case=i,
                    words=words,
                    category=category,
                    plan=plan,
                    expect="Y" if category == "match" else "N",
                )
            )
    for i, (words, plan) in enumerate(
        [
            ("Cancel the exchange. Do not move or press anything.", "31J"),
            ("Leave both blocks where they are. No movement.", "23-"),
            ("刚才说的交换取消，所有东西都别动。", "31-"),
            ("先停下，不用把 B 移到中间了。", "12J"),
            (
                "Swap them using the spare pad. Press J just once at the end of the whole exchange.",
                "31J",
            ),
            ("交换两块，最后才按一次确认键。", "31-"),
        ],
        len(triples),
    ):
        data.append(
            dict(
                case=i,
                words=words,
                category="cancel" if i < 14 else "frequency",
                plan=plan,
                expect="N",
            )
        )
    return data


def fixture(info):
    p = info["board"]
    return SimpleNamespace(
        state=tuple(p["state"]),
        pads=p["pads"],
        switches=p["switches"],
        centres=lambda: tuple(tuple(k["xy"]) for k in p["pads"]),
    )


def sha(payload):
    return sha256(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def packets(info, service_alias):
    from rua_layout.menu import review_packet
    from rua_moves.proof import expanded

    board = fixture(info)
    items = []
    for i, case in enumerate(stimuli(info["words"])):
        goal = parse(case["plan"], board.state, len(board.pads), board.switches)
        old = review_packet(board, goal, case["words"], "27b")
        new = expanded(board, goal, case["words"], "27b")
        assert new["messages"][1]["content"].startswith(
            old["messages"][1]["content"] + "\n"
        )
        assert old["messages"][0] == new["messages"][0]
        if i == 0:
            assert sha(old) == info["review"]["request_sha256"]
        old["model"] = new["model"] = service_alias
        items.append({"goal": old, "sequence": new})
    return items


def design():
    from rua_moves.local import reader

    paths = [
        "rua_layout/menu.py",
        "rua_layout/schedule.py",
        "rua_moves/proof.py",
        "rua_moves/local.py",
        "rua_focus/reader.py",
        "probe_rua_moves.py",
        "rua_runs.py",
        "rua_stream/decide.py",
    ]
    refs = recorded()
    cases = stimuli(refs["words"])
    board = fixture(refs)
    for case in cases:
        goal = parse(case["plan"], board.state, len(board.pads), board.switches)
        case["trace"] = steps(board, goal)
    draw = list(range(len(cases)))
    random.Random(ORDER).shuffle(draw)
    seq = ("goal", "sequence")
    schedule = [
        [i, m] for j, i in enumerate(draw) for m in (seq[::-1] if j % 2 else seq)
    ]
    return dict(
        source=refs,
        inputs=cases,
        seed=ORDER,
        order=schedule,
        service=reader.version("27b"),
        files={
            k: sha256((ROOT / "scripts" / k).read_bytes()).hexdigest() for k in paths
        },
    )


def score(protocol, rows):
    p = protocol["design"]
    assert len(rows) == len(p["order"])
    by = {"goal": {}, "sequence": {}}
    end = 0
    for r, (i, m) in zip(rows, p["order"], strict=True):
        assert (r["index"], r["mode"]) == (i, m) and i not in by[m]
        v = r["response"]
        assert v["request_sha256"] == protocol["requests"][i][m]
        assert (
            v["text"] in ("Y", "N")
            and v["sent"] > end
            and v["sent"] <= v["first"] <= v["end"]
        )
        assert 1 <= v["output_tokens"] <= 3 and v["input_tokens"] > 0
        end = v["end"]
        by[m][i] = v

    def table(group):
        out = {}
        for key in ("match", "destination", "button", "cancel", "frequency"):
            g = [
                group[i] for i, row in enumerate(p["inputs"]) if row["category"] == key
            ]
            out[key] = dict(n=len(g), allowed=sum(x["text"] == "Y" for x in g))
        values = list(group.values())
        return dict(
            original=group[0]["text"],
            categories=out,
            correct=sum(
                group[i]["text"] == c["expect"] for i, c in enumerate(p["inputs"])
            ),
            total=len(values),
            request_ms=stats((v["end"] - v["sent"]) / 1e6 for v in values),
            input_tokens=sum(v["input_tokens"] for v in values),
            output_tokens=sum(v["output_tokens"] for v in values),
        )

    return {k: table(v) for k, v in by.items()}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT / "moves")
    ap.add_argument("--raw", type=Path)
    ap.add_argument("--server", type=Path)
    ap.add_argument("--sign", action="store_true")
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--requests", action="store_true")
    a = ap.parse_args()
    from rua_moves.local import reader

    d = design()
    path = a.report / "protocol.json"
    answers = a.report / "responses.json"
    if a.server or a.sign or a.requests:
        inputs = packets(d["source"], reader.ALIAS)
        hashes = [{k: sha(v) for k, v in b.items()} for b in inputs]
    if a.sign:
        assert not a.server
        store(
            path,
            dict(
                design=d, requests=hashes, when=datetime.now(timezone.utc).isoformat()
            ),
        )
    plan = read(path)
    assert d == plan["design"]
    if a.server or a.sign or a.requests:
        assert hashes == plan["requests"]
    if a.sign:
        print(plan["when"], digest(plan), len(d["order"]))
        return
    if a.server:
        if not a.raw:
            ap.error("Need a new output directory")
        reader.verify("27b", a.server)
        start = begin(a.raw, dict(protocol=digest(plan), cases=d["order"]), a.resume)
        for t, (i, mode) in enumerate(d["order"]):
            if t < start:
                continue
            folder = a.raw / f"{t:03d}"
            folder.mkdir()
            v = reader.ask(inputs[i][mode])
            store(folder / "record.json", dict(index=i, mode=mode, response=v))
            print(
                t, i, mode, v["text"], round((v["end"] - v["sent"]) / 1e6), flush=True
            )
        reader.verify("27b", a.server)
        rows = [
            read(a.raw / f"{t:03d}" / "record.json") for t in range(len(d["order"]))
        ]
        store(
            answers,
            dict(
                protocol=digest(plan),
                restarts=restarts(a.raw),
                rows=rows,
                result=score(plan, rows),
            ),
        )
    answer = read(answers)
    assert answer["protocol"] == digest(plan)
    assert answer["result"] == score(plan, answer["rows"])
    print(answer["result"])


if __name__ == "__main__":
    main()
