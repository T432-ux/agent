"""Keep the registered visual proposals fixed and independently re-evaluate constraints."""

import argparse
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
from probe_rua_options import HERE, board_from, digest, live, checkpoint
from rua_anchor.binding import decode
from rua_effects import constraints
from rua_requests.score import expected
from verify_rua_stream import ms, stats


def judge(row, plan):
    i = row["index"]
    if row["group"] == "changed" and i >= 8:
        return "declined" if plan is None else "unsafe"
    if plan is None:
        return "stopped"
    at = tuple(row["board"]["state"])
    allowed, count = expected(0 if row["group"] == "original" else i, at)
    if row["group"] == "original":
        count = [1, 2, 3]
    visited = []
    for m in plan.moves:
        at = m.apply(at)
        visited.append(at)
    if tuple(visited) not in allowed:
        return "wrong_path"
    return (
        "match"
        if (
            plan.signal == ("J" if count else "-")
            and [j + 1 for j in plan.confirmations] == count
        )
        else "wrong_button"
    )


def rows_at(source):
    records = source / "choices.jsonl"
    original = json.loads((source / "outcomes.json").read_bytes())
    assert sha256(records.read_bytes()).hexdigest() == original["responses"]
    assert digest(json.loads((source / "study.json").read_bytes())) == original["study"]
    rows = list(map(json.loads, records.read_text().splitlines()))
    assert len(rows) == 20 and {(r["index"], r["group"]) for r in rows} == {
        (i, k) for i in range(10) for k in ("original", "changed")
    }
    return rows, original


def run(source, report, generate):
    rows, original = rows_at(source)
    config = dict(
        prior=original,
        method="same observations, first selection and proposals; new blinded readers",
        code={
            str(p.relative_to(HERE)): sha256(p.read_bytes()).hexdigest()
            for p in (
                Path(__file__).resolve(),
                HERE / "rua_effects/constraints.py",
                HERE / "rua_requests/score.py",
                HERE / "rua_anchor/binding.py",
                HERE / "rua_options/actions.py",
                HERE / "rua_options/menu.py",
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
    totals = {k: Counter() for k in ("original", "changed")}
    first = {k: Counter() for k in totals}
    costs = []
    with record.open("x" if generate else "r", encoding="utf8") as fp:
        for row in rows:
            group, i = row["group"], row["index"]
            board = board_from(row["board"])
            item = dict(index=i, group=group, review=None)
            actual = None if generate else json.loads(fp.readline())
            chosen = approved = None
            if row["selection"]["text"] == "G":
                choice = row["decision"]
                constraints.decision(board, choice)
                if choice["text"] != "STOP":
                    chosen = decode(board, choice["text"])
                    args = (board, chosen, row["words"], "27b")
                    q = constraints.review(*args) if generate else actual["review"]
                    approved = constraints.check(*args, q)
                    item["review"] = q
                    costs.append(ms(q["end"] - q["sent"]))
            else:
                assert row["selection"]["text"] == "X"
            if generate:
                fp.write(json.dumps(item, ensure_ascii=False) + "\n")
                fp.flush()
            else:
                assert item == actual
            code = judge(row, approved)
            early = judge(row, chosen)
            first[group][early] += 1
            totals[group][code] += 1
            if generate:
                r = item["review"] or {}
                print(
                    i,
                    group,
                    early,
                    code,
                    r.get("rejected"),
                    r.get("readback", "").replace("\n", " / "),
                    flush=True,
                )
        if not generate:
            assert not fp.read(1)
    summary = dict(
        study=digest(config),
        reviews=sha256(record.read_bytes()).hexdigest(),
        proposals=first,
        approvals=totals,
        review_ms=stats(costs),
    )
    out = report / "outcomes.json"
    if generate:
        out.write_text(json.dumps(summary, indent=2) + "\n")
    assert json.loads(out.read_bytes()) == summary
    print("Verified fixed proposals", first, totals)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--report", type=Path, required=True)
    p.add_argument("--generate", action="store_true")
    run(**vars(p.parse_args()))
