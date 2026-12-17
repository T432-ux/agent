"""Check whether an ordering is required before asking for an identity."""

import argparse
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path

from probe_rua_options import HERE, checkpoint, digest, live, board_from
from probe_rua_effects import rows_at, judge
from rua_anchor.binding import decode
from rua_turns import priority as review
from verify_rua_stream import ms, stats


def run(source, views, report, generate):
    rows, prior = rows_at(source)
    archive = views / "reviews.jsonl"
    log = list(map(json.loads, archive.read_text().splitlines()))
    spec = json.loads((views / "outcomes.json").read_text())
    assert spec["reviews"] == sha256(archive.read_bytes()).hexdigest()
    registered = json.loads((views / "study.json").read_text())
    assert registered["prior"] == prior and digest(registered) == spec["study"]
    plan = dict(
        prior=spec,
        code={
            p.name: sha256(p.read_bytes()).hexdigest()
            for p in (
                Path(__file__).resolve(),
                HERE / "rua_turns/review.py",
                HERE / "rua_turns/priority.py",
            )
        },
    )
    if generate:
        server = Path(os.environ["RUA_SERVER"])
        checkpoint.verify("27b", server)
        assert live(server)["cpu_blocks"] == 18
        report.mkdir(parents=True, exist_ok=False)
        (report / "study.json").write_text(json.dumps(plan, indent=2) + "\n")
    assert plan == json.loads((report / "study.json").read_bytes())
    file = report / "orders.jsonl"
    totals = {k: Counter() for k in ("original", "changed")}
    costs = []
    with file.open("x" if generate else "r", encoding="utf8") as fp:
        for row, pair in zip(rows, log, strict=True):
            index, group = row["index"], row["group"]
            assert (pair["index"], pair["group"]) == (index, group)
            actual = None if generate else json.loads(fp.readline())
            item = dict(index=index, group=group, order=None)
            merged = None
            if "reverse" in pair:
                board = board_from(row["board"])
                first = decode(board, row["decision"]["text"])
                other = dict(pair["reverse"])
                other["text"] = other.pop("choice")
                del other["readback"], other["rejected"]
                args = (board, row["words"], "27b")
                order = review.ask(*args, other) if generate else actual["order"]
                item["order"] = order
                combined = review.combine(board, first, other, order)
                merged = review.verify(board, first, row["words"], "27b", combined)
                if order:
                    costs.append(ms(order["end"] - order["sent"]))
            if generate:
                fp.write(json.dumps(item, ensure_ascii=False) + "\n")
                fp.flush()
                print(
                    index,
                    group,
                    judge(row, merged),
                    (item["order"] or {}).get("text"),
                    flush=True,
                )
            else:
                assert item == actual
            totals[group][judge(row, merged)] += 1
        if not generate:
            assert not fp.read(1)
    constraints = []
    for rec in map(json.loads, file.read_text().splitlines()):
        if rec["order"] is not None:
            idx = rec["index"]
            expected = (
                {4: "B", 5: "A"}.get(idx, "FREE")
                if rec["group"] == "changed"
                else "FREE"
            )
            constraints.append(rec["order"]["text"] == expected)
    summary = dict(
        order_required_correct=sum(constraints),
        order_required_total=len(constraints),
        study=digest(plan),
        reviews=sha256(file.read_bytes()).hexdigest(),
        results=totals,
        order_ms=stats(costs),
    )
    out = report / "outcomes.json"
    if generate:
        out.write_text(json.dumps(summary, indent=2) + "\n")
    assert json.loads(out.read_bytes()) == summary
    print("Verified order intervention", totals)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "views", "report"):
        p.add_argument("--" + name, type=Path, required=True)
    p.add_argument("--generate", action="store_true")
    run(**vars(p.parse_args()))
