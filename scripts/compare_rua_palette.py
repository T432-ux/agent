"""Pair measured action panels with compact program runs using the original camera input."""

import argparse
from itertools import combinations
import json
import lzma
from pathlib import Path

from rua_pairs import matched
from rua_runs import store
import verify_rua_affordance as base

if not __debug__:
    raise RuntimeError("Use assertions")


def collect(folder, baseline, inputs, versions, groups):
    study = base.read(folder / "study.json")
    assert study["schema"] == ("rua-affordance-1" if baseline else "rua-palette-1")
    audit = base.review(folder, study)
    assert audit == base.read(folder / "summary.json")
    with lzma.open(folder / base.ARCHIVE, "rt", encoding="utf8") as f:
        for name in study["batches"]:
            label, m, allowed, rs = json.loads(f.readline())
            assert name == label
            if name not in study["current"]:
                continue
            v = m["version"].copy()
            model, mode, split = v["release"], v.pop("mode"), m["split"]
            extra = [k for k in v["sources"] if k.startswith("scripts/rua_palette/")]
            assert len(extra) == (0 if baseline else 2)
            for path in extra:
                del v["sources"][path]
            assert v == versions.setdefault(model, v)
            by_mode = groups.setdefault(f"{model}-{split}", {})
            assert mode not in by_mode
            rows = audit["batches"][name]["rows"]
            by_mode[mode] = rows
            for t, (p, tr, j) in zip(m["tasks"], rs, strict=True):
                key = t["suite"], t["index"], t["state"]
                photo = [q["image_sha256"] for q in p["requests"]]
                signature = base.digest(
                    [
                        t,
                        allowed[t["bddl_sha256"]],
                        tr["frames"][0],
                        p["initial"],
                        photo,
                        j["native_trace"][:11],
                    ]
                )
                assert signature == inputs.setdefault(key, signature), (name, key)
        assert not f.read(1)
    return base.fingerprint(folder / base.ARCHIVE)


def compare(first, second):
    inputs, versions, groups = {}, {}, {}
    archives = [
        collect(a, i == 0, inputs, versions, groups)
        for i, a in enumerate((first, second))
    ]
    out = {}
    for key, modes in groups.items():
        assert "actions" in modes and len(modes) > 1
        checks = {}
        for a, b in combinations(
            [k for k in ("metric", "image", "actions") if k in modes], 2
        ):
            left, right = modes[a], modes[b]

            def paired(criterion):
                return matched(
                    *(
                        {i: r[criterion] for i, r in enumerate(rows)}
                        for rows in (left, right)
                    )
                )

            checks[a + "-to-" + b] = dict(
                native=paired("native"),
                complete=paired("complete"),
                false_confirmation=paired("false_confirmation"),
                wrong_motion=paired("wrong_motion"),
                by_280=paired("by_280"),
                identical_programs=sum(
                    x["program"] == y["program"]
                    for x, y in zip(left, right, strict=True)
                ),
            )
        out[key] = dict(
            cases=[[r["suite"], r["index"], r["state"]] for r in modes["actions"]],
            scores={k: base.aggregate(v) for k, v in modes.items()},
            paired=checks,
        )
    return dict(archives=archives, distinct_cases=len(inputs), comparisons=out)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--baseline", type=Path, default=base.REPORT)
    ap.add_argument("--panel", type=Path, default=base.REPORT / "palette")
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()
    result = compare(a.baseline, a.panel)
    report = a.panel / "paired.json"
    if a.write:
        store(report, result)
    assert base.read(report) == result
    for k, group in result["comparisons"].items():
        print(k, {name: (r["complete"], r["n"]) for name, r in group["scores"].items()})


if __name__ == "__main__":
    main()
