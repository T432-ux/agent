"""Rebuild the read-only snapshot from upstream public files. Never execute site JS."""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
from pathlib import Path
from statistics import mean

from prepare import STAGE, rows

HERE = Path(__file__).resolve().parent
DEST = HERE / "sources/snapshot.json"
MODELS = {
    "HERON-WorldRUA": "InnerLoop",
    "KnowinAgent-Uni Lite": "KnowinAgent",
    "HexaShell": "HexaShell_1_5",
}
TITLES = {
    "stack_bowls": "套叠三只碗",
    "push_T": "推齐 T 形块",
    "pack_objects_into_box": "把物品装箱",
    "fold_clothes": "折叠衣物",
    "hang_mugs": "挂起马克杯",
    "sweep_blocks": "清扫积木",
    "pour_liquid_into_cup": "倒液体入杯",
    "make_toast": "制作吐司",
    "arrange_largest_number": "排列最大数",
    "sort_nesting_dolls_by_size": "按大小排列套娃",
    "store_laptop_and_headphones": "收纳电脑与耳机",
    "stack_blocks": "堆叠三块积木",
    "cover_blocks": "覆盖积木",
    "match_and_pick_from_conveyor": "匹配传送带物体",
    "swap_blocks": "交换积木并按键",
    "swap_T": "交换 T 形块",
    "press_by_number": "按数字操作按钮",
    "imitate_sorting_sequence": "模仿分类顺序",
    "fasten_screws": "拧紧螺钉",
    "plug_in_charger": "插入充电器",
    "insert_tubes": "插入试管",
    "pour_balls_into_vase": "把小球倒入花瓶",
    "play_Xylophone": "敲击木琴",
    "deposit_coin": "投入硬币",
    "insert_key": "插入钥匙",
    "build_tower": "搭建积木塔",
    "fill_pen_holder": "整理笔筒",
    "classify_objects": "物品分类",
    "put_bottles_into_dustbin": "将瓶子放入垃圾桶",
    "play_tic_tac_toe": "进行井字棋对局",
    "fill_egg_holder": "装满蛋托",
    "organize_table": "整理桌面",
    "make_kong": "麻将开杠",
    "play_stacking_toy": "完成套圈玩具",
    "align_blocks": "对齐积木",
    "general_pickup": "按指令取物",
    "solve_equation": "求解算式",
    "stack_blocks_by_language": "按指令叠积木",
    "classify_objects_by_language": "按指令分类",
    "pick_from_conveyor_by_image": "按图从传送带取物",
    "store_tools_in_toolbox": "收纳工具",
    "pour_by_language": "按指令倾倒",
}


def task_info(upstream, name):
    path = upstream / "task/RoboDojo/tasks" / (name + ".py")
    source = path.read_text(encoding="utf8")
    desc = ""
    for fun in ast.walk(ast.parse(source)):
        if isinstance(fun, ast.FunctionDef) and fun.name == "gen_detailed_instruction":
            desc = ast.literal_eval(
                next(n.value for n in fun.body if isinstance(n, ast.Return))
            )
    steps = int(re.search(r"self\.step_lim\s*=\s*(\d+)", source)[1])
    if not desc:
        raise ValueError(f"Missing description for {name}")
    return {"steps": steps, "detail": desc}


def verify_leaders(source):
    """Fail closed if the official board changes rank or its data layout."""
    pivot = source.index('"HERON-WorldRUA":"agent"')
    mapping = source[source.rfind("{", 0, pivot) : source.index("}", pivot)]
    candidates = {
        a or b
        for a, b in re.findall(r'(?:"([^"]+)"|(\w+)):"agent(?:-[a-z]+)?"', mapping)
    }
    table = []
    for name in candidates:
        m = re.search(
            r'\{model:"' + re.escape(name) + r'",team:"[^"]+"([^}]+)\}', source
        )
        if not m:
            continue
        avg = re.search(r"average:\w+\(([\d.]+),([\d.]+)\)", m[1])
        if avg:
            star = bool(
                re.search(r'(?:^|[,{])"?' + re.escape(name) + r'"?:\[\{title:', source)
            )
            table.append((float(avg[1]), float(avg[2]), name, star))
    independent = [r for r in table if not r[-1]]
    winners = (
        max(independent)[2],
        max(independent, key=lambda r: r[1])[2],
        max(table)[2],
    )
    if len(table) < 12 or winners != tuple(MODELS):
        raise ValueError(
            f"Recheck current tracks, rankings and the dashboard before replacing the snapshot: {winners}"
        )


def official(bundle):
    s = bundle.read_text(encoding="utf-8")
    verify_leaders(s)
    split = re.search(r'(\d{4}-\d\d-\d\dT[^"]+Z)",\w+=JSON.parse\(\'(\{"A1".*?)\'\)', s)
    if (
        not split
        or "one evaluation seed" not in s
        or "Open dimension is not included" not in s
    ):
        raise ValueError("Upstream structure or rules changed. Review before updating.")
    scores = json.loads(split[2])
    result = {}
    for name, slug in MODELS.items():
        if f'"{name}":"{slug}"' not in s and f'{name}:"{slug}"' not in s:
            raise ValueError(f"Review the mapping for {name}")
        record = re.search(
            r'\{model:"' + re.escape(name) + r'",team:"([^"]+)"([^}]+)\}', s
        )
        dims = {
            key: [float(sc), float(sr)]
            for key, sc, sr in re.findall(r"(\w+):\w+\(([\d.]+),([\d.]+)\)", record[2])
        }
        entries = scores[slug]
        if len(entries) != 46:
            raise ValueError(f"Expected 34 base + 12 random entries for {name}")
        for i in (0, 1):
            avg = mean(
                dims[key][i]
                for key in ("generalization", "precision", "longHorizon", "memory")
            )
            if abs(avg - dims["average"][i]) > 0.011:
                raise ValueError((name, avg, dims["average"][i]))
        # A model in the site's rule-differences map is starred. Confirm the
        # status against the human-readable Separate/Mixed page on updates.
        star = bool(re.search(r'(?:^|[,{])"?' + re.escape(name) + r'"?:\[\{title:', s))
        result[name] = {
            "team": record[1],
            "slug": slug,
            "starred": star,
            "dimensions": dims,
            "tasks": {
                task: [m["score"], m["successRate"]] for task, m in entries.items()
            },
        }
    return {
        "generated": split[1],
        "url": "https://robodojo-benchmark.com/assets/" + bundle.name,
        "sha256": hashlib.sha256(bundle.read_bytes()).hexdigest(),
        "models": result,
    }


def history():
    root = STAGE.parent
    coverage = json.loads((root / "dojo/range/coverage.json").read_bytes())["families"][
        "27b-AgentRUA"
    ]
    supplement = json.loads((root / "sample500/dojo/summary.json").read_bytes())[
        "runs"
    ]["sample500-00-27b"]
    counts = {}
    for name, task in coverage["by_task"].items():
        successes = sum(
            part["success"]
            for seed in task["seeds"].values()
            for part in seed["parts"].values()
        )
        counts[name] = [successes, task["observed"]]
    if (
        not supplement["aligned"]
        or supplement["seed"] != 1
        or supplement["task"] != "imitate_sorting_sequence"
    ):
        raise ValueError("Review the stage 4 supplement")
    details = list(supplement["official"]["details"].values())
    if coverage["by_task"][supplement["task"]]["seeds"]["1"]["count"]:
        raise ValueError("Duplicate batch")
    counts[supplement["task"]][0] += sum(r["success"] for r in details)
    counts[supplement["task"]][1] += len(details)
    return counts


def evidence():
    result = []
    for stage, filename, group, seen, scope, success in [
        (
            5,
            STAGE.parent / "stage5/episodes.csv",
            "batch",
            "previously_seen",
            "scope",
            "passed",
        ),
        (6, STAGE / "episodes.csv", "group", "seen", "kind", "native"),
    ]:
        groups = {}
        for row in rows(filename):
            if row[scope] != "native":
                continue
            key = (row["task"], row[group], row["seed"], row[seen])
            groups.setdefault(key, []).append(row)
        for (task, batch, seed, repeat), batch_rows in groups.items():
            result.append(
                {
                    "stage": stage,
                    "task": task,
                    "group": batch,
                    "seed": int(seed),
                    "seen": bool(int(repeat)),
                    "n": len(batch_rows),
                    "success": sum(int(r[success]) for r in batch_rows),
                    "layouts": [int(r["layout"]) for r in batch_rows],
                    "score": round(
                        100 * mean(float(r["native_score"]) for r in batch_rows), 3
                    )
                    if stage == 6
                    else None,
                }
            )
    return result


def build(bundle, upstream):
    snapshot = official(bundle)
    tasks = json.loads((STAGE.parent / "dojo/range/catalog.json").read_bytes())["tasks"]
    base = history()
    snapshot["tasks"] = {}
    for name, raw in tasks.items():
        record = dict(
            title=TITLES[name],
            group=raw["dimension"],
            old=base[name],
            **task_info(upstream, name),
        )
        if record["group"] == "Generalization":
            rnd = task_info(upstream, name + "_random")
            record["random"] = rnd
        snapshot["tasks"][name] = record
    snapshot["evidence"] = evidence()
    if len(tasks) != 42 or sum(n for _, n in base.values()) != 267:
        raise ValueError("Unexpected scope")
    return snapshot


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("robodojo", type=Path)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    value = build(args.bundle, args.robodojo)
    encoded = (json.dumps(value, indent=2, ensure_ascii=False) + "\n").encode()
    if args.write:
        DEST.write_bytes(encoded)
    elif encoded != DEST.read_bytes():
        raise SystemExit("Source or snapshot differs")
    print(
        value["generated"],
        len(value["tasks"]),
        len(value["evidence"]),
        "native groups split by exposure",
    )
    print(
        [
            (k, v["starred"], v["dimensions"]["average"])
            for k, v in value["models"].items()
        ]
    )
