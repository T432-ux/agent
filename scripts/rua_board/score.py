"""Offline coverage check and four-dimension arithmetic for one frozen sim run.

This is an input validator, not the benchmark's evaluator. Nothing here runs a
policy, chooses a checkpoint or connects to a leaderboard. Scores use [0,1] on
input and [0,100] on output. Native success is a separate, binary observation.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path
from statistics import mean

DEFAULT = Path(__file__).parent / "sources/snapshot.json"
FIELDS = (
    "task",
    "slot",
    "scope",
    "attempt",
    "seed",
    "policy_sha256",
    "protocol_sha256",
    "layout_sha256",
    "success",
    "score_01",
)
DIMS = {
    "Generalization": "generalization",
    "Precision": "precision",
    "Long-Horizon": "longHorizon",
    "Memory": "memory",
}
N = 1700


def slots(snapshot):
    result = {}
    for task, item in snapshot["tasks"].items():
        group = item["group"]
        if group == "Open":
            continue
        variants = (task, task + "_random") if group == "Generalization" else (task,)
        for name in variants:
            for i in range(50 // len(variants)):
                result[name, i] = (group, task)
    if len(result) != N or len(set(result.values())) != 34:
        raise ValueError("任务清单与四维赛道不符")
    return result


def template(snapshot):
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(FIELDS)
    for name, index in slots(snapshot):
        writer.writerow([name, index, "native", 1] + [""] * (len(FIELDS) - 4))
    return out.getvalue()


def valid_digest(digest):
    return bool(re.fullmatch(r"[0-9a-f]{64}", digest))


def metrics(pairs):
    data = list(pairs)
    return [mean(item[i] for item in data) for i in (0, 1)]


def present(pair):
    return {"score": round(float(pair[0]), 6), "sr": round(float(pair[1]), 6)}


def evaluate(text, snapshot=None):
    if not isinstance(text, str) or len(text) > 1_200_000:
        raise ValueError("请提供 UTF-8 CSV，最多 120 万字符")
    if snapshot is None:
        snapshot = json.loads(DEFAULT.read_bytes())
    expected = slots(snapshot)
    # File.text() discards the UTF-8 BOM, while Python's UTF-8 decoder
    # preserves it. Hash the same logical CSV payload through all three paths.
    text = text.removeprefix("\ufeff")
    table = csv.DictReader(io.StringIO(text, newline=""), strict=True)
    try:
        if tuple(table.fieldnames or []) != FIELDS:
            raise ValueError("表头不一致，请用下载的模板。阶段六混合记录不可直接导入。")
        result = _read(table, expected, snapshot)
    except csv.Error as exc:
        raise ValueError(f"CSV 第 {table.line_num} 行格式错误") from exc
    result["input_sha256"] = hashlib.sha256(text.encode("utf8")).hexdigest()
    result["reference_generated"] = snapshot["generated"]
    return result


def _read(table, expected, snapshot):
    consumed, scored, layouts = set(), {}, set()
    identity = None
    for row in table:
        i = table.line_num
        if None in row or None in row.values():
            raise ValueError(f"第 {i} 行列数不符")
        row = {k: v.strip() for k, v in row.items()}
        name, idx = row["task"], row["slot"]
        if (
            not re.fullmatch(r"(0|[1-9][0-9]?)", idx)
            or (name, int(idx)) not in expected
        ):
            raise ValueError(f"第 {i} 行任务或序号不在原生四维清单中")
        slot = name, int(idx)
        if row["scope"] != "native" or row["attempt"] != "1":
            raise ValueError(f"第 {i} 行含改口、专项或重试")
        if slot in consumed:
            raise ValueError(f"第 {i} 行任务序号重复")
        consumed.add(slot)
        if not any(row[k] for k in FIELDS[4:]):
            continue
        if not re.fullmatch(r"0|[1-9]\d{0,8}", row["seed"]):
            raise ValueError(f"第 {i} 行种子无效")
        if not all(
            valid_digest(row[k])
            for k in ("policy_sha256", "protocol_sha256", "layout_sha256")
        ):
            raise ValueError(f"第 {i} 行缺少有效的小写 SHA-256")
        key = (row["seed"], row["policy_sha256"], row["protocol_sha256"])
        if identity is not None and key != identity:
            raise ValueError(f"第 {i} 行混用了种子、策略版本或协议")
        identity = key
        layout = expected[slot][1], row["layout_sha256"]
        if layout in layouts:
            raise ValueError(f"第 {i} 行同一基础题重复使用布局")
        layouts.add(layout)
        if row["success"] not in ("0", "1"):
            raise ValueError(f"第 {i} 行成功标志须为 0 或 1")
        try:
            value = Decimal(row["score_01"])
        except InvalidOperation as exc:
            raise ValueError(f"第 {i} 行分数无效") from exc
        if not value.is_finite() or not 0 <= value <= 1:
            raise ValueError(f"第 {i} 行原生分数必须在 0 到 1 之间")
        scored[slot] = (value * 100, Decimal(row["success"]) * 100)
    parts = {name: [] for _, name in expected.values()}
    missing = {}
    for slot, (_, task) in expected.items():
        if slot in scored:
            parts[task].append(scored[slot])
        else:
            missing.setdefault(slot[0], []).append(slot[1])
    tasks = {k: metrics(v) for k, v in parts.items() if len(v) == 50}
    dims = {}
    for group in DIMS:
        keys = [k for k, t in snapshot["tasks"].items() if t["group"] == group]
        if all(k in tasks for k in keys):
            dims[group] = metrics(tasks[k] for k in keys)
    result = {
        "complete": not missing,
        "observed": len(scored),
        "expected": N,
        "missing": missing,
        "policy": identity[1] if identity else None,
        "protocol": identity[2] if identity else None,
        "seed": identity[0] if identity else None,
        "tasks": {k: present(v) for k, v in tasks.items()},
        "dimensions": {k: present(v) for k, v in dims.items()},
        "average": None,
        "gaps": None,
    }
    if not missing:
        avg = metrics(dims.values())
        result["average"] = present(avg)
        result["gaps"] = {}
        for model, ref in snapshot["models"].items():

            def diff(label, pair, ref=ref):
                a, b = ref["dimensions"][label]
                return {
                    "score": round(a - float(pair[0]), 6),
                    "sr_pp": round(b - float(pair[1]), 6),
                }

            result["gaps"][model] = {
                "average": diff("average", avg),
                **{k: diff(DIMS[k], v) for k, v in dims.items()},
            }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--template", type=Path, help="Write an empty 1,700-slot CSV. Never overwrite."
    )
    source.add_argument("--csv", type=Path, help="Local first-attempt native results.")
    args = parser.parse_args()
    snapshot = json.loads(DEFAULT.read_bytes())
    if args.template:
        with args.template.open("x", encoding="utf-8-sig", newline="") as f:
            f.write(template(snapshot))
        return
    try:
        result = evaluate(args.csv.read_bytes().decode("utf8"), snapshot)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
