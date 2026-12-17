"""Freeze the 500-episode comparison by IDs and availability only, never by scores."""

from collections import Counter
from hashlib import sha256
import argparse
import json
from pathlib import Path

from verify_rua_suites import combine, read

ROOT = Path(__file__).resolve().parents[1] / "docs/agent-rua"
OUT = ROOT / "sample500"
LIMIT = 500
FAMILY = "27b-AgentRUA"
ORIGINAL = ("unified", "unified/extended")


def old_cells():
    parts = {}
    for folder in ORIGINAL:
        for label, batch in read(ROOT / folder / "summary.json")["batches"].items():
            model, split = label.split("-", 1)
            if model != "27b" or split in parts:
                raise ValueError(f"Unexpected batch {label}")
            parts[split] = batch["rows"]
    return combine(parts)


def rank(name):
    return sha256(("agent-rua-500/" + name).encode()).hexdigest()


def plan():
    files = [
        "dojo/range/coverage.json",
        "dojo/range/catalog.json",
        "dojo/study.json",
        "unified/coverage.json",
    ] + [
        f"{folder}/{name}.json" for folder in ORIGINAL for name in ("study", "summary")
    ]
    hashes = {f: sha256((ROOT / f).read_bytes()).hexdigest() for f in files}
    cells = old_cells()
    positions = sorted(cells, key=lambda k: (k[2], rank(f"{k[0]}/{k[1]}")))[:LIMIT]
    assert len(cells) == 1290 and len(positions) == LIMIT
    assert len({k[:2] for k in positions}) == 130
    existing = read(ROOT / files[0])["families"][FAMILY]
    tasks = existing["by_task"]
    initial = {t: r["observed"] for t, r in tasks.items() if r["observed"]}
    assert len(initial) == 39 and sum(initial.values()) == 259
    allocated = Counter()
    for _ in range(LIMIT - sum(initial.values())):
        chosen = min(initial, key=lambda t: (initial[t] + allocated[t], rank(t)))
        allocated[chosen] += 1
    schedule = []
    for i, (task, count) in enumerate(allocated.items()):
        assert not tasks[task]["seeds"]["1"]["parts"] and 0 < count <= 25
        schedule.append(
            dict(tag=f"sample500-{i:02d}-27b", task=task, seed=1, count=count)
        )
    return dict(
        limit=LIMIT,
        family=FAMILY,
        inputs=hashes,
        libero=[list(k) for k in positions],
        dojo_initial=initial,
        dojo_exclusions=sorted(tasks.keys() - initial.keys()),
        dojo_add=schedule,
    )


def verify():
    if not __debug__:
        raise RuntimeError("Verification requires assertions")
    result = read(OUT / "plan.json")
    assert result == plan()
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--create", action="store_true")
    if parser.parse_args().create:
        OUT.mkdir(parents=True, exist_ok=True)
        with (OUT / "plan.json").open("x", encoding="utf-8") as stream:
            json.dump(plan(), stream, indent=2)
            stream.write("\n")
    checked = verify()
    print(
        "LIBERO",
        len(checked["libero"]),
        "Dojo",
        sum(checked["dojo_initial"].values()),
        "+",
        sum(t["count"] for t in checked["dojo_add"]),
        "in",
        len(checked["dojo_add"]),
        "batches",
    )
