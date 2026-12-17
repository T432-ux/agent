"""Compare device deployments or tool menus on the same LIBERO task and reset."""

import argparse
from collections import Counter, defaultdict
from itertools import combinations
import json
import lzma
import math
from pathlib import Path
import random

from rua_pairs import matched
from rua_runs import store
import verify_rua_unified as base

if not __debug__:
    raise RuntimeError("Enable assertions")


def paired_tasks(left, right, *, iterations=10000):
    """Resample whole tasks, stratified by suite. Do not treat resets as IID tasks."""
    if not left or set(left) != set(right):
        raise ValueError("Unpaired cases")
    clusters = defaultdict(list)
    for key in sorted(left):
        if type(left[key]) is not bool or type(right[key]) is not bool:
            raise ValueError("Need binary outcomes")
        suite, index, _ = key
        clusters[suite, index].append(int(right[key]) - int(left[key]))
    by_suite = defaultdict(list)
    for (suite, _), values in sorted(clusters.items()):
        by_suite[suite].append((sum(values), len(values)))
    changes = [sum(c) for c in clusters.values()]
    rng = random.Random(386449)
    samples = []
    for _ in range(iterations):
        gain = n = 0
        for values in by_suite.values():
            for x, k in rng.choices(values, k=len(values)):
                gain += x
                n += k
        samples.append(100 * gain / n)
    samples.sort()
    return dict(
        tasks=len(clusters),
        better=sum(x > 0 for x in changes),
        worse=sum(x < 0 for x in changes),
        unchanged=changes.count(0),
        difference_pp=round(100 * sum(changes) / len(left), 3),
        descriptive_interval_pp=[
            round(samples[math.ceil(q * iterations) - 1], 3) for q in (0.025, 0.975)
        ],
        draws=iterations,
    )


def paired(left, right):
    if left.keys() != right.keys() or not left:
        raise ValueError("Panels do not match")
    keys = sorted(left)
    out = {}
    for f in ("native", "complete", "wrong_motion", "false_confirmation", "by_280"):
        a, b = [{key: rows[key][f] for key in keys} for rows in (left, right)]
        table = matched(a, b)
        # Episode-level p-values assume independent pairs. Only report counts.
        out[f] = {
            k: table[k] for k in ("n", "left", "right", "counts", "difference_pp")
        }
        if f == "complete":
            out[f]["clusters"] = paired_tasks(a, b)
            out[f]["changes"] = {
                label: [list(k) for k in sorted(table["ids"][label])]
                for label in ("gained", "lost")
            }
    out["route_changes"] = dict(
        Counter(
            left[k]["route"] + " to " + right[k]["route"]
            for k in keys
            if left[k]["route"] != right[k]["route"]
        )
    )
    return out


def gather(folder, observations, actor):
    study = base.read(folder / "study.json")
    assert study["schema"] == ("rua-desk-1" if actor == "desk" else "rua-unified-1")
    report = base.review(folder, study)
    assert report == base.read(folder / "summary.json")
    panels = {}
    with lzma.open(folder / base.ARCHIVE, "rt", encoding="utf8") as stream:
        for name in study["batches"]:
            tag, m, allowed, records = json.loads(stream.readline())
            assert tag == name
            if m["split"] not in ("mixed-00", "mixed-45", "transfer"):
                continue
            v = m["version"]
            cells = {}
            for t, data, row in zip(
                m["tasks"], records, report["batches"][name]["rows"], strict=True
            ):
                key = t["suite"], t["index"], t["state"]
                basis = [
                    t,
                    allowed[t["bddl_sha256"]],
                    data[2]["native_trace"][:11],
                    data[1]["controls"][:10],
                    v["libero"],
                    v["versions"],
                    v["step_limit"],
                    v["hz"],
                    v["settle"],
                ]
                assert base.digest(basis) == observations.setdefault(
                    key, base.digest(basis)
                )
                same = {k: v[k] for k in ("sources", "views", "tools", "selection")}
                assert same == observations.setdefault(actor, same)
                turn = data[0]["turns"][0]
                frame = data[1]["frames"][0]
                exposure = (frame["fingerprint"], turn["picture"])
                request = turn["request"]["request_sha256"]
                # Require matching request bytes when the view and profile match.
                request_key = (actor, key, v["profile"], exposure)
                assert request == observations.setdefault(request_key, request)
                assert key not in cells
                cells[key] = row | dict(survey=exposure)
            assert (v["release"], m["split"]) not in panels
            panels[v["release"], m["split"]] = cells
    return panels


def same_survey(arms):
    """Post-hoc sensitivity subset. Never substitute it for the primary denominator."""
    if len(arms) < 2:
        raise ValueError("Require at least two deployments")
    keys = set(arms[0])
    if not keys or any(keys != set(a) for a in arms[1:]):
        raise ValueError("Every deployment must cover the same panel")
    return sorted(k for k in keys if len({a[k]["survey"] for a in arms}) == 1)


def compare(first, second=None, others=()):
    states = {}
    all_routes = {}
    for d in (first, *others):
        routes = gather(d, states, "unified")
        if routes.keys() & all_routes.keys():
            raise ValueError("Repeated batch")
        all_routes.update(routes)
    extra = gather(second, states, "desk") if second else {}
    result = {}

    def pair(name, left, right, common=None):
        sets = {"all": sorted(left)}
        if common:
            sets["common_survey"] = common
            sets["pair_same_survey"] = same_survey([left, right])
        if any(r["pilot"] for r in left.values()):
            sets["excluding_development"] = [
                k for k, r in left.items() if not r["pilot"]
            ]
        if len({k[0] for k in left}) > 1:
            sets.update(
                {suite: [k for k in left if k[0] == suite] for suite in base.SMALL}
            )
        if set(left) != set(right) or any(
            left[k]["pilot"] != right[k]["pilot"] for k in left
        ):
            raise ValueError("Incompatible test groups")
        result[name] = {
            group: paired({k: left[k] for k in keys}, {k: right[k] for k in keys})
            for group, keys in sets.items()
        }

    for split in ("mixed-00", "mixed-45", "transfer"):
        present = [m for m in ("4b", "27b", "fast") if (m, split) in all_routes]
        if len(present) >= 2:
            arms = [all_routes[m, split] for m in present]
            common = same_survey(arms)
            for a, b in combinations(present, 2):
                tag = f"{split}-{a}-to-{b}"
                left, right = all_routes[a, split], all_routes[b, split]
                pair(tag, left, right, common)
                result[tag]["all"]["survey_differences"] = [
                    dict(
                        key=list(k),
                        left=list(left[k]["survey"]),
                        right=list(right[k]["survey"]),
                    )
                    for k in sorted(left)
                    if left[k]["survey"] != right[k]["survey"]
                ]
        for m in present:
            if (m, split) in extra:
                pair(f"{split}-{m}-to-desk", all_routes[m, split], extra[m, split])
    assert result
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--first", type=Path, default=base.REPORT)
    ap.add_argument("--desk", type=Path)
    ap.add_argument("--others", nargs="*", type=Path)
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()
    others = (
        (a.first / "aux-4b", a.first / "aux-fast") if a.others is None else a.others
    )
    result = compare(a.first, a.desk, others)
    out = (a.desk or a.first) / "paired.json"
    if a.write:
        store(out, result)
    assert base.read(out) == result
    for k, v in result.items():
        stats = v["all"]["complete"]
        print(k, stats["counts"], stats["clusters"])


if __name__ == "__main__":
    main()
