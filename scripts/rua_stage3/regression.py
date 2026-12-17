"""Run and independently re-audit the two frozen G1 visual regression sets."""

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "runs/g1_baseline_20261214"
sys.path.insert(0, str(BASE))
import audit  # noqa: E402
import motion_check  # noqa: E402

SUITES = {
    "triple": "--triple",
    "motion": "--spatial",
    "unseen": "--unseen",
    "free": "--counterfactual",
    "transfer": "--transfer",
    "paired": "--paired",
}


def run(folder, executor):
    if not executor.is_file():
        raise FileNotFoundError(executor)
    folder.mkdir(parents=True)
    for name in ("paired_preflight.json", "triple_preflight.json"):
        shutil.copyfile(BASE / name, folder / name)
    for suite, flag in SUITES.items():
        cmd = [
            sys.executable,
            "-B",
            str(BASE / "motion_check.py"),
            "--executor",
            str(executor.absolute()),
            "--initial-view",
            "--out",
            str(folder / suite),
            flag,
        ]
        subprocess.run(cmd, cwd=ROOT, check=True)


def score(folder):
    """Reuse the original manifest, goal, SQLite, command, path and final-state checks."""
    for name in ("paired_preflight.json", "triple_preflight.json"):
        if audit.read(folder / name) != audit.read(BASE / name):
            raise ValueError(f"Image preflight differs from the frozen suite: {name}")
    sources = audit.read(folder / "triple/snapshot.json")["sources"]
    groups = {"triple": [], "regression": []}
    # The historical auditor locates input batches relative to its module. The
    # generator still reads its immutable scenes from BASE, never from this run.
    original = audit.HERE
    try:
        audit.HERE = folder
        for suite in SUITES:
            if audit.read(folder / suite / "snapshot.json")["sources"] != sources:
                raise ValueError(f"Inconsistent runtime snapshot: {suite}")
            rows, _ = audit.visual(suite)
            for row in rows:
                m = audit.read(folder / suite / row["case"] / "g1_metrics.json")
                if (m["max_turns"], m["max_tokens"], m["timeout_s"], m["tool_image_budget"]) != (9, 400, 60, 2):
                    raise ValueError(f"Unexpected budget: {row['case']}")
            groups["triple" if suite == "triple" else "regression"].extend(rows)
        return {
            "sources": sources,
            **{
                name: {"overall": audit.pooled(rows), "costs": audit.decision_costs(rows), "rows": rows}
                for name, rows in groups.items()
            },
        }
    finally:
        audit.HERE = original


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--executor", type=Path, default=ROOT / ".venv/bin/python")
    parser.add_argument("--audit-only", action="store_true")
    parser.add_argument("--server", type=Path, help="Verify a local serve.py launch before running")
    args = parser.parse_args()
    folder = args.out.resolve()
    if not args.audit_only:
        if args.server:
            from serve import verify_live

            verify_live(args.server)
        run(folder, args.executor)
    result = score(folder)
    summary = folder / "summary.json"
    if args.audit_only:
        if summary.exists() and audit.read(summary) != result:
            raise ValueError("Summary differs from re-audited evidence")
    else:
        motion_check.save(summary, result)
    for name in ("triple", "regression"):
        group = result[name]
        print(name, json.dumps(group["overall"], ensure_ascii=False))
        print("failed", [r["case"] for r in group["rows"] if not r["passed"]])
    if any(not row["passed"] for name in ("triple", "regression") for row in result[name]["rows"]):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
