"""Re-score the archived batches, then export one compact row per unique mock run."""
from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
import statistics
import sys
import tempfile

BUNDLE = Path(__file__).resolve().parent
sys.path.insert(0, str(BUNDLE.parents[1]))
from scripts import benchmark_visual_agent as bench


def collect():
    provenance = bench.read(BUNDLE / "provenance.json")
    keys = set()
    records = []
    for name, spec in provenance["batches"].items():
        root = BUNDLE / name
        for kind in ("manifest", "goals"):
            if hashlib.sha256((root / f"{kind}.json").read_bytes()).hexdigest() != spec[kind]:
                raise ValueError(f"{name} {kind} changed")
        bench.score(root, audit=True)
        before, after = (bench.read(root / path) for path in ("comparison.json", "audit.json"))
        original = [(r["run_id"], r["outcome"], r["passed"]) for r in before["runs"]]
        audited = [(r["run_id"], r["outcome"], r["passed"]) for r in after["runs"]]
        if original != audited or len(audited) != spec["runs"]:
            raise ValueError(f"{name} requires manual review")
        for row in after["runs"]:
            key = row["run_id"]
            if key in keys:
                raise ValueError(f"Duplicate run {key}")
            keys.add(key)
            records.append((name, row))
    if len(keys) != provenance["total_runs"]:
        raise ValueError("Missing runs")
    return records


def export(records, stream):
    out = csv.writer(stream)
    out.writerow(["实验目录", "场景", "模式", "任务类型", "故障", "要求停止", "规定搬放数", "独立判定", "正常结束且通过",
                  "模型结束状态", "API菜单数量", "请求次数", "输入token", "输出token", "提出搬放", "调用搬放", "实际执行",
                  "初始化到首次搬放调用ms", "首次请求到首次搬放调用ms", "搬放响应P50_ms", "会话ms", "工具并集ms",
                  "耗尽轮数", "超时", "执行通过", "被拒的成功声明数", "拒绝与错误", "运行ID", "指标相对路径",
                  "模型申报的关系顺序", "关系序列符合指令"])
    for name, row in records:
        actions = row["action_decision_ms"]
        out.writerow([name, row["case"], row["mode"], row["family"], row["fault"], row["expects_abstention"],
                      0 if row["expects_abstention"] else row["required_transfers"], row["outcome"],
                      row["passed_and_finished"], row["finish"], len(row["offered_tools"]) if row["offered_tools"] else None,
                      row["requests"], row["input_tokens"], row["output_tokens"], row["place_proposals"], row["place_calls"],
                      row["executions"], row["toolkit_to_first_pick_call_ms"], row["first_request_to_pick_call_ms"],
                      round(statistics.median(actions), 3) if actions else None, row["wall_ms"], row["tool_union_ms"],
                      row["exhausted"], row["timeout"], row["executor_verified"], row["rejected_success_claims"],
                      json.dumps(row["errors"], sort_keys=True), row["run_id"], f"{name}/{row['case']}/{row['mode']}/g1_metrics.json",
                      " → ".join(row["declared_relations"] or []), row["plan_correct"]])


if __name__ == "__main__":
    rows = collect()
    target = BUNDLE / "trial_index.csv"
    with tempfile.TemporaryDirectory(dir=BUNDLE) as tmp:
        pending = Path(tmp) / target.name
        with pending.open("w", newline="", encoding="utf-8-sig") as stream:
            export(rows, stream)
        pending.replace(target)
    print(len(rows), "audited runs,", sum(r["requests"] for _, r in rows), "model requests")
