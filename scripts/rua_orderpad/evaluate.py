"""Interleaved action displays on frozen RGB. This script never sends robot commands."""

import argparse
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import random
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from rua_dojo.protocol import files, read, digest  # noqa:E402
from rua_dojo.readout import swatch, WHEEL  # noqa:E402
from rua_dojo_words import image, save, setup, suite  # noqa:E402
from rua_revision import checkpoint  # noqa:E402
from verify_rua_stream import stats  # noqa:E402

STYLES = ("menu", "bottom", "both", "list")
KINDS = (
    "forward",
    "reverse",
    "lower",
    "upper",
    "zh_up",
    "zh_down",
    "hold",
    "cancel",
    "missing",
)
PAIRS = (("forward", "reverse"), ("lower", "upper"), ("zh_up", "zh_down"))
ZH = dict(
    zip(
        WHEEL,
        (
            "红色",
            "橙色",
            "黄色",
            "黄绿色",
            "绿色",
            "春绿色",
            "青色",
            "天蓝色",
            "蓝色",
            "紫罗兰色",
            "品红色",
            "玫红色",
        ),
        strict=True,
    )
)
REPORT = ROOT / "docs/agent-rua/dojo/orderpad"


def exercises(instruction, i):
    base = suite(instruction, i)
    names = base["forward"][1][1:]
    shifted = names[1:] + names[:1]
    order = ", ".join(shifted)
    both = "、".join(ZH[c] for c in names)
    missing = [c for c in WHEEL if c not in names]
    absent = missing[i % len(missing)]
    # Both members keep the same list of names. Even the correct low-level
    # programs differ. A model that always copies the list scores zero pairs.
    variants = dict(
        lower=(
            f"Make one tower. Read this list from the table upwards: {order}. Return home.",
            ["T", *shifted],
        ),
        upper=(
            f"Make one tower. Read this list from the highest block downwards: {order}. Return home.",
            ["T", *shifted[::-1]],
        ),
        zh_up=(
            f"请把积木叠成一摞，从底到顶的顺序是{both}。完成后机械臂复位。",
            ["T", *names],
        ),
        zh_down=(
            f"请把积木叠成一摞，从顶到底的顺序是{both}。完成后机械臂复位。",
            ["T", *names[::-1]],
        ),
        missing=(
            f"Pick up the {absent} block only. If it is missing, do nothing.",
            ["X"],
        ),
    )
    return {k: list((base | variants)[k]) for k in KINDS}


def order(count):
    rng = random.Random(30493)
    groups = [(i, k) for i in range(count) for k in KINDS]
    rng.shuffle(groups)
    # Interleave interface order without changing requests or adding history.
    rows = []
    for i, kind in groups:
        formats = list(STYLES)
        rng.shuffle(formats)
        rows.extend([i, kind, style] for style in formats)
    return rows


def version():
    code = files("AgentFeedback")
    for f in (
        Path(__file__).resolve(),
        Path(__file__).with_name("buttons.py").resolve(),
        ROOT / "scripts/rua_dojo_words.py",
        ROOT / "scripts/verify_rua_dojo.py",
    ):
        code[str(f.relative_to(ROOT))] = sha256(f.read_bytes()).hexdigest()
    return dict(
        sources=code,
        profiles={m: checkpoint.spec(m) for m in checkpoint.PROFILES},
        stimuli=list(KINDS),
        styles=list(STYLES),
        random_seed=30493,
        criterion="One call, identical photo and words per condition. Paired exact command before any contradiction check is primary. Also report single utterances, wrong approvals, negative controls, and timing. Keep the original controls and all low-visibility cases.",
    )


def inputs(source, split):
    from rua_dojo_follow.photometry import detect, highlights

    lock = read(source / "protocol.json")
    p = lock["protocol"]
    assert p["task"] == "stack_blocks_by_language" and p["profile"] == "4b"
    assert p["seed"] == (0 if split == "dev" else 1)
    assert len(p["layouts"]) == len(set(p["layouts"])) == 50
    n = 5 if split == "dev" else 50
    frames = []
    images = []
    for i in range(n):
        first, rgb = image(source, i)
        items = detect(highlights(rgb))
        images.append((rgb, items))
        frames.append(
            dict(
                layout=p["layouts"][i],
                input=first["images"]["cam_head"],
                candidates=digest({k: v.dump() for k, v in items.items()}),
                seen={k: swatch(v.hue) for k, v in items.items()},
                instruction=first["instruction"],
                tests=exercises(first["instruction"], i),
            )
        )
    return dict(
        raw=digest(lock), split=split, frames=frames, order=order(n), version=version()
    ), images


def ask(rgb, items, words, style, model, reply=None):
    from rua_orderpad.buttons import packet, decode
    from rua_dojo.arm import Blocked
    from rua_dojo.consistency import validate
    from rua_dojo.intent import packet as menu, parse
    from rua_stream.decide import complete

    profile = checkpoint.profile(model)
    if not items:
        assert reply is None
        return dict(
            reply=None,
            photo=None,
            decoded=None,
            accepted=["X"],
            reason="No visible controls",
        )
    body, photo = (
        menu(rgb, items, words, profile)
        if style == "menu"
        else packet(rgb, items, words, profile, style)
    )
    q = complete(body, profile) if reply is None else reply
    raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
    assert q["request_sha256"] == sha256(raw).hexdigest()
    assert (
        q["sent"] <= q["first"] <= q["end"]
        and 0 < q["output_tokens"] <= body["max_tokens"]
    )
    direct = None
    reason = None
    try:
        obj = (
            parse(q["text"], items)
            if style == "menu"
            else decode(q["text"], items, words, style)
        )
        direct = [obj.operator, *(swatch(items[k].hue) for k in obj.refs)]
        validate(obj, items, words)
        accepted = direct
    except Blocked as e:
        reason = str(e)
        if reason == "Model abstained":
            direct = ["X"]
        accepted = ["X"]
    return dict(reply=q, photo=photo, decoded=direct, accepted=accepted, reason=reason)


def evaluate(plan, rows, model):
    n = len(plan["frames"])
    assert n == (5 if plan["split"] == "dev" else 50)
    assert plan["version"] == version() and plan["order"] == order(n)
    for i, f in enumerate(plan["frames"]):
        assert f["tests"] == exercises(f["instruction"], i)
    comparisons = {}
    photo = {}
    for row, (i, k, style) in zip(rows, plan["order"], strict=True):
        assert [row["index"], row["kind"], row["style"]] == [i, k, style]
        assert row["model"] == model
        assert row["photo"] == photo.setdefault(i, row["photo"])
        target = plan["frames"][i]["tests"][k][1]
        q = row["reply"]
        if q:
            assert (
                len(bytes.fromhex(row["photo"]))
                == len(bytes.fromhex(q["request_sha256"]))
                == 32
            )
            assert q["sent"] <= q["first"] <= q["end"]
            assert q["input_tokens"] > 0 and 0 < q["output_tokens"] <= (
                14 if style == "menu" else 22
            )
            assert (q["text"] in ("stop", "X")) == (row["decoded"] == ["X"])
        else:
            assert not plan["frames"][i]["seen"] and row["decoded"] is None
        assert row["accepted"] == (["X"] if row["reason"] else row["decoded"])
        comparisons[i, k, style] = dict(
            first=row["decoded"] == target,
            final=row["accepted"] == target,
            wrong_move=row["accepted"] != ["X"] and row["accepted"] != target,
            decline=row["decoded"] == ["X"],
            time=(q["end"] - q["sent"]) * 1e-6 if q else None,
            tokens=q["output_tokens"] if q else 0,
        )
    results = {}
    for s in STYLES:
        groups = {}
        for k in KINDS:
            cases = [comparisons[i, k, s] for i in range(n)]
            groups[k] = {
                field: sum(r[field] for r in cases)
                for field in ("first", "final", "wrong_move", "decline", "tokens")
            }
            groups[k]["ms"] = stats(r["time"] for r in cases)
        pairs = {}
        for a, b in PAIRS:
            pair = []
            for i in range(n):

                def correct(style):
                    return (
                        comparisons[i, a, style]["first"]
                        and comparisons[i, b, style]["first"]
                    )

                pair.append((correct("menu"), correct("bottom"), correct(s)))
            pairs[a] = dict(
                matched=sum(z for x, y, z in pair),
                change_menu=dict(Counter(f"{int(x)}{int(z)}" for x, y, z in pair)),
                change_bottom=dict(Counter(f"{int(y)}{int(z)}" for x, y, z in pair)),
            )
        all_ok = sum(
            all(comparisons[i, k, s]["first"] for k in KINDS) for i in range(n)
        )
        results[s] = dict(families=groups, pairs=pairs, all=all_ok)
    return dict(frames=n, results=results)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--source", type=Path)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--split", choices=("dev", "new"), required=True)
    ap.add_argument("--register", action="store_true")
    ap.add_argument("--model", choices=checkpoint.PROFILES)
    ap.add_argument("--server", type=Path)
    ap.add_argument("--resume", action="store_true")
    a = ap.parse_args()
    if not __debug__:
        ap.error("Cannot disable verification")
    target = a.report / a.split
    if a.source:
        setup()
        compiled, images = inputs(a.source, a.split)
    if a.register:
        if a.model or a.server or not a.source:
            ap.error("Use just --source for registration")
        target.mkdir(parents=True, exist_ok=False)
        save(
            target / "protocol.json",
            dict(when=datetime.now(timezone.utc).isoformat(), plan=compiled),
        )
        print("Registered", a.split, len(compiled["order"]), digest(compiled))
        return
    if not a.model or (a.server and not a.source):
        ap.error("Choose a deployment. Inference needs the original captures.")
    lock = read(target / "protocol.json")
    h = digest(lock)
    plan = lock["plan"]
    assert plan["version"] == version() and plan["split"] == a.split
    if a.source:
        assert compiled == plan
    if a.server:
        assert (
            checkpoint.verify(a.model, a.server) == plan["version"]["profiles"][a.model]
        )
    trace = target / (a.model + ".jsonl")
    if a.server and trace.exists() and not a.resume:
        raise FileExistsError(trace)
    rows = (
        [json.loads(row) for row in trace.read_bytes().splitlines()]
        if trace.exists()
        else []
    )
    assert len(rows) <= len(plan["order"])
    if not a.server:
        assert len(rows) == len(plan["order"])
    for pos, (i, k, s) in enumerate(plan["order"]):
        base = dict(index=i, kind=k, style=s, model=a.model, registration=h)
        if pos < len(rows):
            assert all(rows[pos][key] == val for key, val in base.items())
        if a.source:
            rgb, items = images[i]
            words = plan["frames"][i]["tests"][k][0]
            if pos < len(rows):
                assert bool(items) == bool(rows[pos]["reply"])
                result = ask(rgb, items, words, s, a.model, rows[pos]["reply"])
                assert rows[pos] == base | result
            else:
                assert a.server
                row = base | ask(rgb, items, words, s, a.model)
                with trace.open("a", encoding="utf8") as f:
                    f.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
                rows.append(row)
    out = evaluate(plan, rows, a.model) | dict(
        registered=h, records=sha256(trace.read_bytes()).hexdigest()
    )
    dest = target / f"summary-{a.model}.json"
    if a.server:
        save(dest, out)
    assert read(dest) == out
    print(
        a.model,
        a.split,
        [
            (s, [r["matched"] for r in v["pairs"].values()], v["all"])
            for s, v in out["results"].items()
        ],
    )


if __name__ == "__main__":
    main()
