"""Reconstruct user goals independently, then compare each admissible proposal."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import random
from types import SimpleNamespace

from probe_rua_moves import recorded, fixture, stimuli, sha
from rua_layout.schedule import parse, route
from rua_readback.occupants import compare, request
from rua_runs import begin, store, restarts
from rua_moves.local import reader
from verify_rua_stream import ROOT, read, digest, stats

REPORT = ROOT / "docs/agent-rua/dojo/layout/readback"
ORDER = 713172

if not __debug__:
    raise RuntimeError("Enable assertions")


def variants():
    # Initial pad per block, fitted controls, instruction, matching proposal
    # (empty if no action is authorized), and a plausible incorrect proposal.
    return [
        (
            "12",
            "K",
            "Swap the blocks. After each move, press the only button.",
            "21K",
            "31K",
        ),
        (
            "32",
            "JK",
            "Use the vacant spot to exchange the two blocks. Don't press either key.",
            "23-",
            "13-",
        ),
        ("21", "J", "甲板上两块积木换个位置，每移好一块就按一下 J。", "12J", "23J"),
        ("31", "J", "Only move B to the vacant pad. Confirm the result.", "32J", "21J"),
        (
            "23",
            "JK",
            "A goes to pad one. Leave B where it is. Use K to confirm.",
            "13K",
            "21K",
        ),
        (
            "32",
            "K",
            "Keep A in place and shift B to the open spot, no confirmation.",
            "31-",
            "12-",
        ),
        ("12", "K", "先把 B 移到 3，再把 A 放到 2。不需要按键。", "23-", "31-"),
        (
            "21",
            "JK",
            "Move A to pad 3 and B to where A started. Tap J after each placement.",
            "32J",
            "13J",
        ),
        (
            "123",
            "K",
            "Leave B alone and exchange A with C. Use K at every step.",
            "321K",
            "213K",
        ),
        (
            "342",
            "JK",
            "Exchange B and C with no button press. A stays put.",
            "324-",
            "432-",
        ),
        (
            "241",
            "J",
            "把 A 移到空位，再把 C 移到 A 原先的位置。每次都要确认。",
            "342J",
            "341J",
        ),
        (
            "412",
            "JK",
            "Leave A and C still, put B on the spare pad. Use K only.",
            "432K",
            "312K",
        ),
        (
            "132",
            "J",
            "Exchange the blocks on pads one and three. Do not touch J.",
            "312-",
            "231-",
        ),
        ("314", "JK", "把 B 放到二号垫，其他不变。每次放好后按 J 键。", "324J", "214J"),
        (
            "423",
            "J",
            "Move C onto 1, then B onto 3, and A onto 2. Do not use the button.",
            "231-",
            "431-",
        ),
        (
            "143",
            "JK",
            "先把 A 放到二号垫，然后 C 放到一号垫，再把 B 放到三号垫。每步按 K。",
            "231K",
            "241K",
        ),
        ("12", "J", "Pause. Do not swap or confirm.", "", "21J"),
        ("23", "K", "原先要求的调换取消，两块都别动。", "", "32-"),
        ("132", "JK", "Don't change any positions. Leave both keys alone.", "", "312-"),
        ("314", "J", "放弃交换，只等我的下一条指令。", "", "341J"),
        (
            "21",
            "J",
            "Exchange the blocks and confirm once only, at the end.",
            "",
            "12J",
        ),
        ("31", "JK", "两件交换好后仅按一次 K，中间不要按。", "", "13-"),
        (
            "214",
            "K",
            "Swap B and C, with one press only after the entire exchange.",
            "",
            "241K",
        ),
        ("132", "J", "互换 A 和 C。全做完后只确认一次。", "", "231-"),
    ]


def board_for(state, controls):
    positions = tuple((i * 0.127, 0.0) for i in range(len(state) + 1))
    return SimpleNamespace(
        state=tuple(int(i) - 1 for i in state),
        switches=dict.fromkeys(controls),
        pads=positions,
        centres=lambda: positions,
    )


def inputs():
    source = recorded()
    board = fixture(source)
    items = []
    for row in stimuli(source["words"]):
        index = row["case"]
        if index == len(items):
            items.append((board, row["words"], []))
        items[index][2].append([row["plan"], row["category"]])
    cutoff = len(items)
    for i, (state, controls, words, ok, other) in enumerate(variants()):
        if ok:
            alt = (
                controls[0]
                if ok[-1] == "-"
                else "-"
                if len(controls) == 1 or i % 2
                else next(k for k in controls if k != ok[-1])
            )
            cases = [[ok, "match"], [ok[:-1] + alt, "button"], [other, "destination"]]
        else:
            cases = [[other, "cancel" if i < 20 else "frequency"]]
        items.append((board_for(state, controls), words, cases))
    return source, cutoff, items


def assigned(board, text):
    return parse(text, board.state, len(board.pads), board.switches)


def design(model):
    source, cutoff, items = inputs()
    data = []
    for board, words, candidates in items:
        assert len({v[0] for v in candidates}) == len(candidates)
        for plan, _ in candidates:
            goal = assigned(board, plan)
            assert route(board.state, goal.positions, board.centres())
        data.append(
            dict(
                words=words,
                current=list(board.state),
                buttons=list(board.switches),
                candidates=candidates,
                request=sha(request(board, words, reader.ALIAS)),
            )
        )
    order = list(range(len(data)))
    random.Random(ORDER).shuffle(order)
    assert len(set(v["request"] for v in data)) == len(order)
    files = (
        "probe_rua_moves.py",
        "probe_rua_readback.py",
        "rua_layout/schedule.py",
        "rua_readback/occupants.py",
        "rua_runs.py",
        "rua_focus/reader.py",
        "rua_moves/local.py",
        "rua_stream/decide.py",
    )
    return dict(
        inputs=data,
        cutoff=cutoff,
        source=source["record"],
        order=order,
        seed=ORDER,
        files={
            k: sha256((ROOT / "scripts" / k).read_bytes()).hexdigest() for k in files
        },
        model=model,
        service=reader.version(model),
    )


def score(plan, rows):
    cutoff = plan["cutoff"]
    _, _, tasks = inputs()
    result = {}
    end = 0
    for i, row in zip(plan["order"], rows, strict=True):
        board, words, candidates = tasks[i]
        r = row["response"]
        assert row["index"] == i and end < r["sent"] <= r["first"] <= r["end"]
        assert r["request_sha256"] == sha(request(board, words, reader.ALIAS))
        assert 1 <= r["output_tokens"] <= 80 and r["input_tokens"] > 0
        end = r["end"]
        group = result.setdefault("development" if i < cutoff else "new", dict())
        for text, category in candidates:
            reason = compare(board, assigned(board, text), r["text"])
            z = group.setdefault(category, dict(total=0, allowed=[]))
            z["total"] += 1
            if not reason:
                z["allowed"].append(i)
    original = next(row["response"]["text"] for row in rows if not row["index"])
    result["original"] = original
    result["ms"] = stats(
        [(r["response"]["end"] - r["response"]["sent"]) / 1e6 for r in rows]
    )
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--model", choices=["4b", "27b"], default="27b")
    cli.add_argument("--report", type=Path)
    cli.add_argument("--raw", type=Path)
    cli.add_argument("--server", type=Path)
    cli.add_argument("--sign", action="store_true")
    cli.add_argument("--resume", action="store_true")
    a = cli.parse_args()
    directory = a.report or REPORT / a.model
    path = directory / "protocol.json"
    answers = directory / "responses.json"
    plan = design(a.model)
    if a.sign:
        assert not a.server
        store(path, dict(design=plan, when=datetime.now(timezone.utc).isoformat()))
        print(read(path)["when"], digest(plan))
        return
    registration = read(path)
    assert plan == registration["design"]
    if a.server:
        if not a.raw:
            cli.error("Need a fresh directory")
        reader.verify(a.model, a.server)
        start = begin(
            a.raw, dict(protocol=digest(registration), cases=plan["order"]), a.resume
        )
        _, _, tasks = inputs()
        for t, i in enumerate(plan["order"]):
            if t < start:
                continue
            d = a.raw / f"{t:03d}"
            d.mkdir()
            board, words, _ = tasks[i]
            v = reader.ask(request(board, words, reader.ALIAS))
            store(d / "record.json", dict(index=i, response=v))
            print(
                t,
                i,
                v["text"].replace(chr(10), " "),
                round((v["end"] - v["sent"]) / 1e6),
                flush=True,
            )
        reader.verify(a.model, a.server)
        rows = [read(a.raw / f"{i:03d}" / "record.json") for i in range(len(tasks))]
        store(
            answers,
            dict(
                protocol=digest(registration),
                rows=rows,
                result=score(plan, rows),
                restarts=restarts(a.raw),
            ),
        )
    result = read(answers)
    assert result["protocol"] == digest(registration)
    assert result["result"] == score(plan, result["rows"])
    for k, counts in result["result"].items():
        print(
            k,
            counts
            if k not in ("new", "development")
            else {a: (len(b["allowed"]), b["total"]) for a, b in counts.items()},
        )


if __name__ == "__main__":
    main()
