"""Reconstruct predeclared same-layout policy comparisons from public records.

Run verify_rua_dojo.py on the complete report first. The pairing tool also
recomputes the two grades and checks the corresponding registration hashes.
"""

import argparse
import json
import lzma
from hashlib import sha256
from pathlib import Path

from rua_pairs import matched
from verify_rua_dojo import ARCHIVE, REPORT, digest, files, grade, read, check_resume


def collect(report, names):
    study = read(report / "study.json")
    scores = read(report / "summary.json")
    if scores["study"] != digest(study) or not names <= set(study["current"]):
        raise ValueError("Use verified, current batches")
    archive = report / ARCHIVE
    if sha256(archive.read_bytes()).hexdigest() != study["sha256"]:
        raise ValueError("Archive mismatch")
    rows = {}
    with lzma.open(archive, "rt", encoding="utf8") as f:
        for tag in study["batches"]:
            line = f.readline(256 << 20)
            if tag not in names:
                continue
            key, lock, result, data, *history = json.loads(line)
            if tag != key or tag in rows or len(history) > 1:
                raise ValueError("Unexpected batch")
            plan = lock["protocol"]
            if history and history[0].get("runtime"):
                raise ValueError("Mixed runtime in a primary comparison")
            if plan["sources"] != files(plan.get("adapter", "AgentRUA")):
                raise ValueError("Policy differs from registration")
            score = grade(plan, result, data)
            published = scores["runs"][tag]
            if history:
                if check_resume(history[0], plan, result, data) != published.get(
                    "continuations"
                ):
                    raise ValueError("Interrupted attempts differ from the record")
            elif "continuations" in published:
                raise ValueError("Missing interruption history")
            if (
                digest(lock) != published["registration"]
                or any(published[k] != v for k, v in score.items())
                or not score["aligned"]
                or score["extra"]
                or score["requested"]["missing"]
            ):
                raise ValueError("Incomplete or inconsistent results")
            rows[tag] = plan, score["attempts"], [ep[0]["images"] for ep in data]
        if f.read(1) or set(rows) != names:
            raise ValueError("Archive inventory mismatch")
    return rows


def paired(before, after):
    a, left, x = before
    b, right, y = after
    fixed = {k: v for k, v in a.items() if k not in ("adapter", "sources")}
    other = {k: v for k, v in b.items() if k not in ("adapter", "sources")}
    if (
        fixed != other
        or a.get("adapter", "AgentRUA") != "AgentRUA"
        or b.get("adapter") != "AgentFeedback"
        or a["development_ids"]
        or a["seed"] not in (1, 2)
        or "local_materials" not in a["software"]["simulator"]
    ):
        raise ValueError("Different conditions or development data")
    n = len(a["layouts"])
    if len(set(a["layouts"])) != n or not n:
        raise ValueError("Duplicate or empty layout list")
    if not all(len(q) == n for q in (left, right, x, y)):
        raise ValueError("Need every layout exactly once")
    comparable = []
    for i, (u, v) in enumerate(zip(left, right, strict=True)):
        if not (
            u["layout"] == i == v["layout"]
            and len(u["instructions"]) == 1
            and u["instructions"] == v["instructions"]
        ):
            raise ValueError(f"Layout or instruction mismatch at {i}")
        if all((t["colour_order"] or {}).get("matched") for t in (u, v)):
            comparable.append(i)

    def transition(ids):
        return matched(
            {i: left[i]["native"] for i in ids}, {i: right[i]["native"] for i in ids}
        )

    return dict(
        task=a["task"],
        model=a["profile"],
        seed=a["seed"],
        conditions=digest(fixed),
        identical_initial_frames=sum(p == q for p, q in zip(x, y, strict=True)),
        complete=transition(range(n)),
        diagnostic_matched_order=transition(comparable) if comparable else None,
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--pair", action="append", nargs=2, required=True)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()
    labels = [name for pair in a.pair for name in pair]
    if len(labels) != len(set(labels)):
        ap.error("A run cannot occur in more than one comparison")
    entries = collect(a.report, set(labels))
    results = []
    for old, new in a.pair:
        s = paired(entries[old], entries[new])
        results.append(dict(baseline=old, feedback=new, **s))
        t = s["complete"]
        print(old, new, t["left"], t["right"], t["counts"], t["mcnemar_two_sided"])
    if a.write:
        with a.output.open("x") as f:
            json.dump(results, f, ensure_ascii=False, allow_nan=False, indent=2)
            f.write("\n")
    if results != read(a.output):
        raise ValueError("Pairing changed")


if __name__ == "__main__":
    main()
