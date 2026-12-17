"""Audit exhaustive state coverage, with no reruns of viewpoint episodes.

Uses only the standard library by default. The compact verifier independently
reconstructs both sets of scores. An optional physics replay covers just the
additional blocks, since the regular viewpoint replay covers the earlier ones.
"""

import argparse
from collections import Counter
import json
from pathlib import Path
import shutil

import verify_rua_compact as base
from verify_rua_compact import ROOT, aggregate, digest, fingerprint, read
from rua_runs import restarts

REPORT = ROOT / "docs/agent-rua/coverage"
VIEW = REPORT.parent / "viewpoint"
GROUPS = {
    "objects": ("libero_object", range(10), 13, 370),
    "pairs": ("libero_10", (0, 1, 7), 7, 129),
}
MODELS = ("4b", "27b", "fast")


def selected_ids(rows):
    return [(r["suite"], r["index"], r["state"]) for r in rows]


def cohort(rows, group, describe=aggregate):
    suite, indices, start, n = GROUPS[group]
    by_id = selected_ids(rows)
    keys = {(suite, i, k) for i in indices for k in range(50)}
    if set(by_id) != keys or len(by_id) != len(keys):
        raise ValueError(f"Missing, extra or repeated episode in {suite}")
    fresh = [r for r in rows if r["state"] >= start]
    assert len(fresh) == n

    def summarize(selection):
        result = describe(selection)
        reasons = Counter(
            r.get("reason") or r.get("status") or "no reason"
            for r in selection
            if not r.get("complete")
        )
        result["failures"] = dict(sorted(reasons.items()))
        result["by_task"] = {}
        for i in indices:
            matches = [r for r in selection if r["index"] == i]
            assert len({r.get("language") for r in matches}) == 1
            result["by_task"][str(i)] = dict(
                language=matches[0].get("language"),
                **describe(matches),
            )
        return result

    return dict(fresh=summarize(fresh), full=summarize(rows))


def write_new(path, value):
    with path.open("x", encoding="utf8") as f:
        json.dump(value, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write("\n")


def locks(folder, model):
    inputs, registered = {}, {}
    for group in GROUPS:
        f = f"lock-{group}-{model}.json"
        lock = read(folder / f)
        assert (lock["driver"], lock["model"], lock["group"]) == (
            fingerprint(ROOT / "scripts/rua_coverage.py"),
            model,
            group,
        )
        for tag, block in lock["batches"].items():
            assert tag.startswith(group + "-")
            assert (
                0
                < len(block["schedule"])
                == block["groups"][model + "-sweep"]["n"]
                <= 40
            )
            registered[model + "-" + tag] = [f, tag]
        inputs[group] = lock
    assert len({digest(rec["prior"]) for rec in inputs.values()}) == 1
    assert len({rec["version"] for rec in inputs.values()}) == 1
    return inputs, registered


def pack(root, model, raw, source):
    root.mkdir(parents=True, exist_ok=False)
    for g in GROUPS:
        f = f"lock-{g}-{model}.json"
        shutil.copy2(raw / f, root / f)
    docs, registered = locks(root, model)
    batches = list(registered)
    study = dict(
        schema="rua-coverage-1",
        model=model,
        protocols={g: digest(s) for g, s in docs.items()},
        batches=batches,
        current=batches,
        registered=registered,
        comparisons=[],
        frozen=[[batches[0], n] for n in batches[1:]],
        restarts={n: rs for n in batches if (rs := restarts(raw / n))},
    )
    write_new(root / "study.json", study)
    base.pack(raw, root, study, source)


class Collector:
    def __init__(self):
        self.metas = {}
        self.input_hashes = {}

    def collect(self, name, m, rs):
        self.metas[name] = m
        for i, (t, (p, tr, _)) in enumerate(zip(m["tasks"], rs, strict=True)):
            self.input_hashes[name, i] = [
                digest([t, tr["frames"][:3], p["initial"]]),
                digest([q["request_sha256"] for q in p["requests"]]),
            ]


def prior(view, source):
    c = Collector()
    study = read(view / "study.json")
    before = base.review(view, study, source=source, collect=c.collect)
    assert before == read(view / "summary.json")
    return c, study, before


def review(root, model, past, simulate=(), source=None, packing=False):
    c, viewpoint, original = past
    docs, registered = locks(root, model)
    study = read(root / "study.json")
    assert study["schema"] == "rua-coverage-1" and study["model"] == model
    assert study["batches"] == study["current"] == list(registered)
    assert study["registered"] == registered
    assert study["protocols"] == {g: digest(s) for g, s in docs.items()}
    added = Collector()
    current = base.review(root, study, simulate, source, collect=added.collect)
    archive = root / "summary.json"
    if packing:
        write_new(archive, current)
    assert current == read(archive)
    seeds = docs["objects"]["prior"]
    assert set(seeds) == {"dev", "followup"}
    controller = docs["objects"]["version"]
    results = {g: [] for g in GROUPS}
    identity = {}
    states = {}
    origin = {}

    def record(coll, name, items, split, expected):
        m = coll.metas[name]
        v = m["version"]
        assert v["release"] == model and v["mode"] == "sweep"
        assert digest(v) == controller
        assert m["split"] == split and selected_ids(m["tasks"]) == list(
            map(tuple, expected)
        )
        rows = items["batches"][name]["rows"]
        assert selected_ids(rows) == selected_ids(m["tasks"])
        for j, (t, r) in enumerate(zip(m["tasks"], rows, strict=True)):
            suite = t["suite"]
            (key,) = [g for g, (u, *_) in GROUPS.items() if suite == u]
            assert int(t["state"]) == t["state"]
            recent = t["state"] >= GROUPS[key][2]
            if name in registered:
                assert split.startswith(key + ("-fresh-" if recent else "-earlier-"))
            else:
                assert not recent
            assert (suite, t["index"], t["state_sha256"]) not in states
            task = (suite, t["index"], t["state_sha256"])
            states[task] = t["state"]
            k = (suite, t["index"], t["state"])
            assert k not in identity
            identity[k] = coll.input_hashes[name, j]
            results[key].append(r)

    for split, expected in seeds.items():
        names = [
            n
            for n in viewpoint["current"]
            if c.metas[n]["version"]["release"] == model
            and c.metas[n]["version"]["mode"] == "sweep"
            and c.metas[n]["split"] == split
        ]
        (name,) = names
        if split == "followup":
            assert name in viewpoint["registered"]
        origin[name] = digest([c.metas[name], original["batches"][name]])
        record(c, name, original, split, expected)
    for name, (_, tag) in registered.items():
        g = tag.split("-")[0]
        record(added, name, current, tag, docs[g]["batches"][tag]["schedule"])
    report = dict(
        study_sha256=digest(study),
        earlier=origin,
        model=model,
        groups={g: cohort(results[g], g) for g in GROUPS},
    )
    path = root / "grid.json"
    if packing:
        write_new(path, report)
    assert report == read(path)
    for g, entry in report["groups"].items():
        for key, stats in entry.items():
            print(
                model,
                g,
                key,
                {
                    k: stats[k]
                    for k in (
                        "complete",
                        "native",
                        "stable",
                        "n",
                        "wrong_motion",
                        "false_confirmation",
                    )
                },
            )
    return identity, results


def compare(left, right, match_packets):
    a, ar = left
    b, br = right
    assert a.keys() == b.keys()
    for k, h in a.items():
        assert h[0] == b[k][0]
        if match_packets:
            assert h[1] == b[k][1]
    paired = {}
    for group in GROUPS:
        cases = {}
        for side in (ar, br):
            for r in side[group]:
                cases.setdefault((r["index"], r["state"]), []).append(r["complete"])
        assert all(len(v) == 2 for v in cases.values())
        paired[group] = {
            panel: dict(
                Counter(
                    f"{int(x)}{int(y)}"
                    for (_, state), (x, y) in cases.items()
                    if state >= floor
                )
            )
            for panel, floor in (("fresh", GROUPS[group][2]), ("full", 0))
        }
    return paired


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--viewpoint", type=Path, default=VIEW)
    ap.add_argument("--model", nargs="+", choices=MODELS, required=True)
    ap.add_argument("--libero-source", type=Path)
    ap.add_argument("--pack-root", type=Path)
    ap.add_argument("--simulate", nargs="*", metavar="BATCH")
    a = ap.parse_args()
    if a.pack_root and not a.libero_source:
        ap.error("--libero-source is required for packing")
    if a.simulate is not None and not a.libero_source:
        ap.error("Physics replay needs --libero-source")
    if a.simulate and len(a.model) > 1:
        ap.error("Choose one model when replaying named batches")
    prev = prior(a.viewpoint, a.libero_source)
    reports = {}
    for model in a.model:
        root = a.report / model
        if a.pack_root:
            pack(root, model, a.pack_root, a.libero_source)
        replay = (
            read(root / "study.json")["batches"]
            if a.simulate == []
            else a.simulate or ()
        )
        reports[model] = review(
            root, model, prev, replay, a.libero_source, bool(a.pack_root)
        )
        for other in reports:
            if other != model:
                print(
                    other,
                    model,
                    compare(reports[other], reports[model], "4b" not in (other, model)),
                )
    print(
        "Verified unique task states, frozen policies, native predicates and prior results."
    )


if __name__ == "__main__":
    main()
