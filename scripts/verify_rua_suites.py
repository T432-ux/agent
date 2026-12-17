"""Reconcile original and supplementary mixed-policy LIBERO runs without double counting."""

import argparse
import json
import lzma
from pathlib import Path

from verify_rua_unified import (
    ARCHIVE,
    REPORT,
    SMALL,
    aggregate,
    digest,
    order,
    read,
    review,
    summary,
)

if not __debug__:
    raise RuntimeError("Run with Python assertions enabled")


def version(v, extra):
    # Both schedulers call the original chooser, simulator and scoring boundary.
    sources = dict(v["sources"])
    if extra:
        for path in ("scripts/rua_extension.py", "scripts/rua_mix_runner.py"):
            sources.pop(path)
    return v | dict(sources=sources)


def combine(parts):
    """Ignore the eight repeated development states in the four primary suites."""
    cells = {}
    for part, rows in parts.items():
        assert [(r["suite"], r["index"], r["state"]) for r in rows] == order(part)
        for row in rows:
            if part == "dev" and row["suite"] != "libero_90":
                continue
            key = row["suite"], row["index"], row["state"]
            if key in cells:
                raise ValueError("A state was evaluated twice")
            cells[key] = row
    return cells


def coverage(cells):
    result = {}
    for s in (*SMALL, "libero_90"):
        tasks = range(90 if s == "libero_90" else 10)
        used = {(i, j) for suite, i, j in cells if suite == s}
        result[s] = dict(
            episodes=len(used),
            total=50 * len(tasks),
            complete_states=[
                j for j in range(50) if all((i, j) in used for i in tasks)
            ],
            complete_tasks=[i for i in tasks if all((i, j) in used for j in range(50))],
        )
        assert all(i in tasks and j in range(50) for i, j in used)
    assert sum(k["episodes"] for k in result.values()) == len(cells)
    return result


def collect(reports, source=None):
    releases = {}
    identities = {}
    archives = []
    for folder in reports:
        study = read(folder / "study.json")
        assert study["schema"] in {"rua-unified-1", "rua-extension-1"}
        result = review(folder, study, source)
        assert result == read(folder / "summary.json")
        archives.append(dict(schema=study["schema"], study=digest(study)))
        with lzma.open(folder / ARCHIVE, "rt", encoding="utf8") as stream:
            for batch in study["batches"]:
                label, m, _, _ = json.loads(stream.readline())
                assert label == batch
                release, part = m["version"]["release"], m["split"]
                identity = version(m["version"], study["schema"] == "rua-extension-1")
                assert identities.setdefault(release, identity) == identity
                out = releases.setdefault(release, {})
                if part in out:
                    raise ValueError(f"Duplicate report for {batch}")
                out[part] = result["batches"][batch]["rows"]
    grades = {}
    for model, parts in releases.items():
        assert "dev" in parts
        cells = combine(parts)
        counts = coverage(cells)
        if any(k.startswith("extra-") for k in parts):
            assert "transfer" in parts and "extra-00" in parts
        # A prefix of the first LIBERO-90 state (14 or 81 tasks) is descriptive only.
        groups = {}
        for k in ["primary", "libero_90"]:
            rows = [
                r
                for r in cells.values()
                if (r["suite"] == "libero_90") == (k == "libero_90")
            ]
            if not rows:
                continue
            expected = 4500 if k == "libero_90" else 2000
            groups[k] = dict(
                full=len(rows) == expected,
                expected=expected,
                observed=summary(rows),
                excluding_pilot=aggregate([r for r in rows if not r["pilot"]])
                if any(not r["pilot"] for r in rows)
                else None,
            )
        grades[model] = dict(
            batches=list(parts),
            identity=digest(identities[model]),
            counts=counts,
            groups=groups,
            total=aggregate(list(cells.values())) if len(cells) == 6500 else None,
        )
    return dict(archives=archives, results=grades)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", nargs="+", type=Path, required=True)
    ap.add_argument("--libero-source", type=Path)
    ap.add_argument("--output", type=Path, default=REPORT / "coverage.json")
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()
    result = collect(args.report, args.libero_source)
    if args.write:
        with args.output.open("x", encoding="utf8") as out:
            json.dump(
                result, out, allow_nan=False, ensure_ascii=False, separators=(",", ":")
            )
            out.write("\n")
    assert result == read(args.output)
    for name, data in result["results"].items():
        for key, group in data["groups"].items():
            v = group["observed"]["total"]
            print(
                name,
                key,
                "full" if group["full"] else "partial",
                "n",
                v["n"],
                "native",
                v["native"],
                "strict",
                v["complete"],
            )


if __name__ == "__main__":
    main()
