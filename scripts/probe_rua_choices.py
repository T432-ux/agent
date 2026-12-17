"""Verify two alternate menus on the same archived public observations."""

import argparse
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
from probe_rua_options import (
    HERE,
    digest,
    live,
    checkpoint,
    readback_inputs,
    run as verify_source,
)
from probe_rua_effects import rows_at, judge
from rua_anchor.binding import decode
from rua_choices import visual
from verify_rua_stream import ms, stats

VIEWS = ("outcome", "reverse")


def run(local, source, report, generate):
    verify_source(local, source, False)
    rows, prior = rows_at(source)
    inputs = readback_inputs(local)
    config = dict(
        prior=prior,
        views=list(VIEWS),
        code={
            str(p.relative_to(HERE)): sha256(p.read_bytes()).hexdigest()
            for p in (
                Path(__file__).resolve(),
                HERE / "rua_choices/visual.py",
                HERE / "probe_rua_effects.py",
            )
        },
    )
    if generate:
        server = Path(os.environ["RUA_SERVER"])
        checkpoint.verify("27b", server)
        assert live(server)["cpu_blocks"] == 18
        report.mkdir(parents=True, exist_ok=False)
        (report / "study.json").write_text(json.dumps(config, indent=2) + "\n")
    assert config == json.loads((report / "study.json").read_bytes())
    record = report / "reviews.jsonl"
    totals = {v: {k: Counter() for k in ("original", "changed")} for v in VIEWS}
    costs = {v: [] for v in VIEWS}
    with record.open("x" if generate else "r", encoding="utf8") as fp:
        for row, (i, group, words, _, rgb, board) in zip(rows, inputs, strict=True):
            assert (i, group, words) == (row["index"], row["group"], row["words"])
            actual = None if generate else json.loads(fp.readline())
            item = dict(index=i, group=group)
            for view in VIEWS if i % 2 == 0 else VIEWS[::-1]:
                plan = None
                if (
                    row["selection"]["text"] == "G"
                    and row["decision"]["text"] != "STOP"
                ):
                    chosen = decode(board, row["decision"]["text"])
                    args = (rgb, board, chosen, words, "27b")
                    q = visual.review(*args, view=view) if generate else actual[view]
                    plan = visual.check(*args, q, view=view)
                    item[view] = q
                    costs[view].append(ms(q["end"] - q["sent"]))
                totals[view][group][judge(row, plan)] += 1
                if generate:
                    print(
                        i,
                        group,
                        view,
                        judge(row, plan),
                        item.get(view, {}).get("choice"),
                        flush=True,
                    )
            if generate:
                fp.write(json.dumps(item, ensure_ascii=False) + "\n")
                fp.flush()
            else:
                assert item == actual
        if not generate:
            assert not fp.read(1)
    summary = dict(
        study=digest(config),
        reviews=sha256(record.read_bytes()).hexdigest(),
        results=totals,
        review_ms={v: stats(costs[v]) for v in VIEWS},
    )
    out = report / "outcomes.json"
    if generate:
        out.write_text(json.dumps(summary, indent=2) + "\n")
    assert json.loads(out.read_bytes()) == summary
    print("Verified paired menus", totals)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for k in ("local", "source", "report"):
        p.add_argument("--" + k, type=Path, required=True)
    p.add_argument("--generate", action="store_true")
    run(**vars(p.parse_args()))
