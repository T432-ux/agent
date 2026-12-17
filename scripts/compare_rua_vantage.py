"""Pair native movements with the prior decisions on exactly the same layouts."""

import argparse
from hashlib import sha256
import json
import lzma
from pathlib import Path

from rua_dojo.protocol import digest, read
from rua_runs import store
import verify_rua_dojo as base
import verify_rua_vantage as current


def load(folder, filename, key, name):
    index = read(folder / "study.json")
    file = folder / filename
    if sha256(file.read_bytes()).hexdigest() != index["sha256"]:
        raise ValueError("Different episode archive")
    with lzma.open(file) as f:
        for tag, line in zip(index[key], f, strict=True):
            if tag == name:
                row = json.loads(line)
                if tag != row[0]:
                    raise ValueError("Unexpected candidate")
                return row
    raise ValueError("Missing candidate")


def prefix(old, new, key):
    n = min(len(old), len(new))
    return next((i for i in range(n) if old[i][key] != new[i][key]), n)


def compare(earlier, revised, frozen):
    a, b = [m[1]["protocol"] for m in (earlier, revised)]
    if not (
        a["adapter"] == "AgentFeedback"
        and b["adapter"] == "AgentVantage"
        and a["profile"] == b["profile"] == "27b"
        and a["seed"] == b["seed"] == frozen["seed"]
        and a["task"] == b["task"] == "stack_blocks_by_language"
        and digest(a) == frozen["source"]
    ):
        raise ValueError("Different comparison")
    count = len(b["layouts"])
    if a["layouts"][:count] != b["layouts"] or count != len(revised[3]):
        raise ValueError("Different layout sequence")
    verified = current.grade(revised, None)
    rows = []
    for i, (old, new, prv, now, rec) in enumerate(
        zip(
            earlier[3][:count],
            revised[3],
            base.check_result(earlier[2])[:count],
            base.check_result(revised[2]),
            frozen["items"][:count],
            strict=True,
        )
    ):
        first = base.check_episode(old)
        second = verified["rows"][i]
        if not (
            i == prv["layout_id"] == now["layout_id"] == rec["layout"]
            and rec["recording"] == digest(old)
            and rec["fingerprint"] == b["layouts"][i]
            and rec["original_pass"] == prv["success"]
            and second["native"] == now["success"]
            and old[0]["instruction"] == new[0]["instruction"]
        ):
            raise ValueError("Episode mismatch")
        branch = rec["branch"]
        changes = second["detail"]["changes"]
        same = prefix(old, new, "action")
        predicted = bool(branch and branch["proposed"])
        matched = bool(
            predicted
            and same == branch["tick"]
            and same < len(new)
            and new[same]["action"] == branch["next_command"]
        )
        rows.append(
            dict(
                layout=i,
                before=prv["success"],
                after=now["success"],
                steps=[first["steps"], second["steps"]],
                first_views=old[0]["images"] == new[0]["images"],
                first_state=old[0]["state"] == new[0]["state"],
                prefix=same,
                predicted=predicted,
                followed=matched,
                reasons=[first["reason"], second["reason"]],
                changes=[c["event"] for c in changes],
            )
        )
    return dict(
        controllers=[earlier[0], revised[0]],
        n=len(rows),
        before=sum(r["before"] for r in rows),
        after=sum(r["after"] for r in rows),
        gained=[r["layout"] for r in rows if not r["before"] and r["after"]],
        lost=[r["layout"] for r in rows if r["before"] and not r["after"]],
        identical_images=sum(r["first_views"] for r in rows),
        identical_state=sum(r["first_state"] for r in rows),
        equal_prefix=sum(r["prefix"] == r["steps"][0] for r in rows),
        predicted=sum(r["predicted"] for r in rows),
        matched=sum(r["followed"] for r in rows),
        rows=rows,
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--base", type=Path, default=base.REPORT)
    ap.add_argument("--report", type=Path, default=current.REPORT)
    ap.add_argument("--write", action="store_true")
    p = ap.parse_args()
    result = compare(
        load(p.base, base.ARCHIVE, "batches", "feedback27-two-c18-v2"),
        load(p.report, "episodes.jsonl.xz", "groups", "vantage-two-27b"),
        read(p.report / "seed-2.json"),
    )
    out = p.report / "paired-2.json"
    if p.write:
        store(out, result)
    if read(out) != result:
        raise ValueError("Different result")
    print({k: v for k, v in result.items() if k != "rows"})
    for r in result["rows"]:
        if r["changes"] or not r["after"]:
            print(r)


if __name__ == "__main__":
    main()
