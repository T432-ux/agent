"""Turn a dedicated native first-pass RoboDojo result tree into a local score CSV.

Read only the selected policy / arx_x5 / seed. Refuse multiple result sets for
one variant instead of selecting the latest or highest score. The caller attests
the run type, provenance and frozen manifests. No simulator or model is run.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
from pathlib import Path

from prepare import digest
from score import DEFAULT, FIELDS, evaluate, template


def unique(items):
    data = {}
    for key, value in items:
        if key in data:
            raise ValueError(f"Duplicate JSON key: {key}")
        data[key] = value
    return data


def read_result(path):
    content = json.loads(path.read_bytes(), object_pairs_hook=unique)
    details = content.get("details") if isinstance(content, dict) else None
    if not isinstance(details, dict) or not details:
        raise ValueError(f"Empty or invalid details in {path}")
    output = []
    for key, entry in details.items():
        if not re.fullmatch(r"0|[1-9][0-9]*", key) or not isinstance(entry, dict):
            raise ValueError(f"Invalid episode key or value in {path}: {key}")
        layout, ok, score = (entry.get(k) for k in ("layout_id", "success", "score"))
        if (
            type(layout) is not int
            or layout < 0
            or type(ok) is not bool
            or type(score) not in (int, float)
            or not 0 <= score <= 1
        ):
            raise ValueError(
                f"Invalid layout_id, success or score in {path} episode {key}"
            )
        output.append((int(key), layout, int(ok), score))
    if len({r[1] for r in output}) != len(output):
        raise ValueError(f"Duplicate layout in {path}")
    # Same numerical episode-ID ordering as scripts/internal/summarize_result.py.
    return sorted(output)


def collect(results, layouts, policy, seed, policy_file, protocol_file):
    if not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*", policy):
        raise ValueError("Use one policy directory name")
    if type(seed) is not int or seed < 0:
        raise ValueError("Invalid seed")
    if not results.is_dir() or not (layouts / str(seed)).is_dir():
        raise ValueError("Check the results root and arx_x5/<seed> layout directory")
    snap = json.loads(DEFAULT.read_bytes())
    rows = list(csv.DictReader(io.StringIO(template(snap))))
    variants = {}
    for row in rows:
        variants.setdefault(row["task"], []).append(row)
    manifests = [digest(policy_file), digest(protocol_file)]
    audit = {}
    run_label = None
    for task, variant in variants.items():
        root = results / task / policy / "arx_x5"
        matches = sorted(root.glob(f"{seed}_*/*/_result.json"))
        if not matches:
            continue
        if len(matches) > 1:
            raise ValueError(
                f"More than one native run for {task}. Keep first attempts separate."
            )
        path = matches[0]
        label = path.parent.parent.name
        if run_label and run_label != label:
            raise ValueError(
                f"Different checkpoint or action options: {run_label}, {label}"
            )
        run_label = label
        records = read_result(path)
        selected = records[: len(variant)]
        audit[task] = {
            "path": path.relative_to(results).as_posix(),
            "sha256": digest(path),
            "episodes": [r[0] for r in selected],
            "layouts": [r[1] for r in selected],
            "extra": len(records) - len(selected),
        }
        for row, (_, layout, ok, score) in zip(
            variant[: len(selected)], selected, strict=True
        ):
            source = layouts / str(seed) / f"{task}_{layout}.json"
            row.update(
                seed=str(seed),
                policy_sha256=manifests[0],
                protocol_sha256=manifests[1],
                layout_sha256=digest(source),
                success=str(ok),
                score_01=str(score),
            )
    if not audit:
        raise ValueError(
            "No matching _result.json for this policy, embodiment and seed"
        )
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=FIELDS)
    writer.writeheader()
    writer.writerows(rows)
    content = output.getvalue()
    report = evaluate(content, snap)
    report["sources"] = audit
    return content, report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "--results",
        type=Path,
        required=True,
        help="First attempts only, e.g. eval_result/RoboDojo",
    )
    cli.add_argument(
        "--layouts", type=Path, required=True, help="Assets/Eval_Layout/RoboDojo/arx_x5"
    )
    cli.add_argument("--policy", required=True, help="Policy directory name")
    cli.add_argument("--seed", type=int, required=True)
    cli.add_argument(
        "--policy-file",
        type=Path,
        required=True,
        help="Frozen bundle or policy manifest to hash",
    )
    cli.add_argument(
        "--protocol-file",
        type=Path,
        required=True,
        help="Frozen evaluation manifest to hash",
    )
    cli.add_argument(
        "--out",
        type=Path,
        required=True,
        help="New directory for native.csv and report.json",
    )
    args = vars(cli.parse_args())
    out = args.pop("out")
    try:
        content, report = collect(**args)
        out.mkdir(parents=True, exist_ok=False)
        (out / "native.csv").write_bytes(content.encode("utf-8-sig"))
        (out / "report.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf8"
        )
    except (ValueError, OSError) as e:
        cli.error(str(e))
    print(
        f"{report['observed']} / {report['expected']} · {len(report['tasks'])} / 34 tasks"
    )
    print(report["average"] or "Incomplete. No overall score or ranking gap.")


if __name__ == "__main__":
    main()
