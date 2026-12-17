"""Build a short Chinese progress report from audited physical episodes only."""

import argparse
from pathlib import Path

import analyze_rua_feedback as feedback
import verify_rua_contact_results as contact
import verify_rua_fluid as pbd
import verify_rua_dojo_coverage as dojo
import verify_rua_suites as libero
from verify_rua_transfer import read, ROOT

DOC = ROOT / "docs/agent-rua"
MODELS = {"27b": "通用 27B", "4b": "通用 4B", "fast": "Fast-RUA-27B-RL"}
SUITES = {
    "libero_spatial": "Spatial",
    "libero_object": "Object",
    "libero_goal": "Goal",
    "libero_10": "LIBERO-10",
    "libero_90": "LIBERO-90",
}


def pct(k, n):
    return f"{k:,}/{n:,}（{100 * k / n:.1f}%）" if n else "未测"


def coverage(v):
    numbers = list(v["counts"].values())
    n = sum(item["episodes"] for item in numbers)
    all_states = sum(item["total"] for item in numbers)
    assert all_states == 6500 and (v["total"] is not None) == (n == all_states)
    return n, all_states


def get(doc):
    main = doc / "unified"
    parts = [main, main / "aux-4b", main / "aux-fast", main / "extended"]
    verified = libero.collect(parts)
    assert verified == read(main / "coverage.json")
    j = doc / "dojo"
    d = dojo.verify(j, read(j / "range/catalog.json"))
    assert d == read(j / "range/coverage.json")
    mixed = read(main / "summary.json")["batches"]
    extension = read(main / "extended/summary.json")["batches"]
    assert not mixed.keys() & extension.keys()
    actors = {"27b": mixed | extension}
    for m in ("4b", "fast"):
        actors[m] = read(main / ("aux-" + m) / "summary.json")["batches"]
    extra = contact.check(j)
    assert read(j / "contact.json") == extra
    fluid = j / "range/fluid"
    retry = pbd.compare(fluid, j, read(fluid / "materials.json"))
    pairs = (
        ("base27-one-c18", "feedback27-one-c18-v2-joined"),
        ("base27-two-c18", "feedback27-two-c18-v2"),
    )
    trials = feedback.collect(j, {name for pair in pairs for name in pair})
    replication = feedback.pool(trials, pairs)
    assert read(j / "paired-replication.json") == replication
    desk = main / "desk"
    comparison = desk_results(
        actors["27b"],
        read(desk / "summary.json")["batches"],
        read(desk / "transitions.json"),
    )
    return (
        verified["results"],
        d,
        actors,
        (extra, retry),
        replication["pooled"],
        comparison,
    )


def table(rows):
    out = [
        "| 组别 | 回合 | 末步原生 | 严格通过 | 错动 | 误报 |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for label, r in rows:
        n = r["n"]
        assert 0 <= r["complete"] <= r["native"] <= n
        out.append(
            f"| {label} | {n:,} | {pct(r['native'], n)} | {pct(r['complete'], n)} | {r['wrong_motion']} | {r['false_confirmation']} |"
        )
    return "\n".join(out)


def phase(row):
    """Disjoint outcomes, based on observed actions and final status only."""
    assert row["complete"] == (
        row["stable"] and row["confirmed"] and not row["wrong_motion"]
    )
    assert not row["stable"] or row["native"]
    assert not row["native"] or row["ever"]
    assert row["false_confirmation"] == (row["confirmed"] and not row["native"])
    if row["complete"]:
        return "strict"
    if row["native"]:
        return "native_only"
    if not row["moved"]:
        assert not row["confirmed"]
        if row["route"].endswith("X"):
            assert row["text"][-1] == "X"
            return "decline_tool"
        return "decline_parameter" if row["text"][-1] == "X" else "other_block"
    return "false_confirmation" if row["confirmed"] else "stopped"


def outcome_counts(rows):
    from collections import Counter

    counts = Counter(phase(r) for r in rows)
    counts["failed"] = sum(not r["native"] for r in rows)
    counts["before"] = sum(
        counts[k] for k in ("decline_tool", "decline_parameter", "other_block")
    )
    assert counts["before"] == sum(not r["moved"] and not r["native"] for r in rows)
    assert (
        counts["failed"]
        == counts["before"] + counts["false_confirmation"] + counts["stopped"]
    )
    assert counts["strict"] + counts["native_only"] + counts["failed"] == len(rows)
    counts["lost"] = sum(r["ever"] and not r["native"] for r in rows)
    counts["recovered"] = sum(r["recovered"] for r in rows)
    counts["revised"] = sum(r["revised"] for r in rows)
    return counts


def stages(arms, main):
    """Only the same controller, supplement and reset mask as the main table."""
    panels = {}
    for key, data in arms.items():
        assert key.startswith("27b-")
        panels[key.removeprefix("27b-")] = data["rows"]
    cells = libero.combine(panels)
    assert libero.coverage(cells) == main["counts"]
    rows = list(cells.values())
    out = [
        "### 末步没有通过时停在哪一步",
        "",
        "通用 27B。每个失败只进一个主分类。选工具和选参数两列都是模型明确返回 X。其余未动包括无效组合和执行前未通过预检。发出动作后按是否报告完成分两列。三种未动均不包括仿真初始化与推理时的保持动作。",
        "",
        "| 套件 | 末步失败 | 放弃工具 | 放弃参数 | 其余未动 | 动后未确认 | 动后误报 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for code, label in SUITES.items():
        subset = [r for r in rows if r["suite"] == code]
        a = outcome_counts(subset)
        part = "libero_90" if code == "libero_90" else "primary"
        assert (
            libero.aggregate(subset)
            == main["groups"][part]["observed"]["by_suite"][code]["total"]
        )
        out.append(
            f"| {label} | {a['failed']:,} | {a['decline_tool']:,} | {a['decline_parameter']:,} | {a['other_block']:,} | {a['stopped']:,} | {a['false_confirmation']:,} |"
        )
    counts = outcome_counts(rows)
    out += [
        "",
        f"已测部分的末步失败中有 {pct(counts['before'], counts['failed'])}没有发出操作动作。另有 {counts['lost']:,} 局曾达到原生条件，结束时又失去。后者已计入上表。执行前预检拒绝后重新选择的 {counts['revised']:,} 局中，最终严格通过 {counts['recovered']:,} 局。",
        "",
        "这些记录能定位停止的环节。放弃可能源于图像歧义、可用操作不足或模型判断，单看放弃次数无法区分。重新选择也没有反事实对照，不能把全部通过归因于复问。",
    ]
    return "\n".join(out)


def completed_ordered(family):
    """Require all planned seeds, exact counts and one policy source version."""
    rows = [
        r for r in family["runs"].values() if r["task"] == "stack_blocks_by_language"
    ]
    if sorted(r["seed"] for r in rows) != [0, 1, 2]:
        return None
    if not all(
        r["aligned"] and r["observed"] == r["policy_episodes"] == 50 for r in rows
    ):
        return None
    if len({r["source_version"] for r in rows}) != 1:
        return None
    assert all(0 <= r["native"] <= r["observed"] for r in rows)
    return sum(r["native"] for r in rows), sum(r["observed"] for r in rows)


def manipulation(extra):
    details, fluid = extra
    rows = [
        "### 独立的推移、按键、抓取与选工具试验",
        "",
        "这些试验都用通用 27B。下表按控制器列出完整回合与其中的开发布局数。最后一列只看登记时划出的其余布局。同一场景可能用不同版本试过多次，各行不能相加或填进原控制器的配额。",
        "",
        "| 控制器 | 任务 | 种子 | 实际发出动作 | 原生成功 | 误报完成 | 开发布局 | 其余布局成功 |",
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for study in details.values():
        for r in study["records"]:
            k = r["native"]
            count = r["n"]
            fresh = count - r["dev"]
            picked = r["new_success"]
            assert 0 <= picked <= fresh <= count and 0 <= k - picked <= r["dev"]
            assert 0 <= r["moves"] <= count and 0 <= r["false_claim"] <= count - k
            rows.append(
                f"| {r['adapter']} | §{r['task']}§ | {r['seed']} | {r['moves']}/{count} | {pct(k, count)} | {r['false_claim']} | {r['dev']} | {pct(picked, fresh) if fresh else '—'} |"
            )
    rows.extend(
        [
            "",
            "实际发出动作包括为观察而移开手臂。误报指控制器声称完成，最终原生评分失败。可查看[推移对照](dojo/glide/RESULTS.md)、[转向回放](dojo/glide/example/turn.mp4)、[按键对照](dojo/tap/RESULTS.md)、[读卡按键回放](dojo/tap/example/count.mp4)、[统一工具选择](dojo/panel/RESULTS.md)、[语言与预览对照](dojo/panel/request/RESULTS.md)、[同布局得失](dojo/CONTACT_PAIRS.md)、[主动重看](dojo/surface/RESULTS.md)、[双臂交接回放](dojo/surface/example/transfer.mp4)、[双视点夹取](dojo/survey/RESULTS.md)、[拾取回放](dojo/survey/example/shovel.mp4)、[按空位搬放与确认](dojo/layout/RESULTS.md)和[检查完整放置面](dojo/vantage/RESULTS.md)。",
            "",
            "### 流体环境补测",
            "",
            f"[单独处理空的材料参数](dojo/range/fluid/RESULTS.md)后，{fluid['starts']} 个原先无法开始的布局都取得了相机画面。模型放弃 {fluid['abstained']} 局，发出 {fluid['actions']} 步动作，原生成功 {pct(fluid['success'], fluid['starts'])}。这组使用不同的环境适配，保留原始错误和原分母。",
        ]
    )
    return "\n".join(rows)


def desk_results(base_rows, panel_rows, changes):
    """Compare the same physical resets, excluding these repeats from coverage."""
    rows = [
        "### 把工具和参数放在同一张标注图上",
        "",
        "沿用同一通用 27B 和底层执行器。两版同时改变可见信息、图像分辨率和选择次序。使用原入口已经测过的初态。",
        "",
        "| 配对范围 | 末步原生 | 严格通过 | 运动前失败 | 错动 | 误报 |",
        "|---|---:|---:|---:|---:|---:|",
    ]

    def key(r):
        return r["suite"], r["index"], r["state"], r["language"]

    for short, title, n in (
        ("mixed-00", "四套件", 200),
        ("transfer", "LIBERO-90 迁移", 67),
    ):
        tag = "27b-" + short
        paired = changes[short + "-27b-to-desk"]["all"]
        a, b = (x[tag]["rows"] for x in (base_rows, panel_rows))
        assert len(a) == len(b) == len({key(t) for t in a}) == n
        assert {key(t) for t in a} == {key(t) for t in b}
        counts = []
        for records, name in [(a, "original"), (b, "measured")]:
            history = paired[name]
            before = outcome_counts(records)["before"]
            assert before == history["stages"]["before"] and history["n"] == n
            for v in ("native", "complete", "wrong_motion", "false_confirmation"):
                assert sum(bool(r[v]) for r in records) == history[v]
            counts.append(
                (
                    history["native"],
                    history["complete"],
                    before,
                    history["wrong_motion"],
                    history["false_confirmation"],
                )
            )
        cells = [f"{x} → {y}" for x, y in zip(*counts, strict=True)]
        rows.append(f"| {title} {n} 局 | " + " | ".join(cells) + " |")
    rows.extend(
        [
            "",
            "[逐局变化及时间](unified/desk/COMPARISON.md)显示，四套件中更多任务开始执行，严格通过的任务也增加。迁移组也有进步，但错动和误报增多。详见[模型看到的红杯与书](unified/desk/examples/084.png)和[先指认物体](unified/desk/cue/RESULTS.md)。",
        ]
    )
    return "\n".join(rows)


def summary(results, d, actors, extra, replication, comparison):
    main = results["27b"]
    robot = d["families"]["27b-AgentRUA"]
    n, expected = coverage(main)
    total = main["total"]
    headline = (
        "完整五套件的总成功率仍未测得。"
        if total is None
        else f"按每个任务和初态各计一次，末步原生通过 {pct(total['native'], expected)}，严格通过 {pct(total['complete'], expected)}。"
    )
    contents = [
        "# Agent-RUA 在 5090 上的实测进度",
        "第四阶段检验 Agent 能否在不同机器人、任务和布局上自主选工具、根据新观测纠错，并核对整条指令。第三阶段的环境和基线核验[已经完成](stage3_5090/RESULTS.md)。本页只计已归档核验的批次。运行到一半的布局、文字问答、重放和专项试验均不填补主实验分母。",
        "**2026-12-17 已进入[第五阶段](stage5/RESULTS.md)。** 下表保留第四阶段停止采集时的主组数据。RoboDojo 后续补测还有 8 局，连同下表涉及的 259 局，共 267 局。LIBERO 从已有记录抽取了 500 局。见[抽样与停止位置](sample500/PLAN.md)和[视频与图像](MEDIA.md)。",
        "## 两套基准的已归档部分",
        f"- **LIBERO**　通用 27B 统一入口已测 {n:,}/{expected:,} 个任务与初态组合（{100 * n / expected:.1f}%）。四个各含 10 题的套件共 2,000 局，另有 90 题的套件 4,500 局。{headline}"
        + f"\n- **RoboDojo**　通用 27B 原控制器涉及 {robot['tasks_touched']}/42 种任务，有 {robot['task_seed_pairs_complete']}/126 个任务与种子组合达到布局数量要求，完成全部种子的任务 {robot['tasks_finished']}/42。能与策略记录对上的配额为 {robot['eligible_positions']:,}/{d['required']:,}，这只是覆盖度。模拟器使用 6.0.1 兼容环境，正式榜单仍未提交。"
        + "\n- **实体机器人**　未接入。数字音频与摄像头仿真不代表麦克风、执行器和真实世界验证。",
        "## LIBERO",
        "### 同一组四套件前五个初态",
        table(
            [
                (MODELS[m], actors[m][m + "-mixed-00"]["summary"])
                for m in ("4b", "27b", "fast")
            ]
        ),
        "四套件每题 5 局。三组都要自行判断使用什么工具。三者中有 193 局首帧逐字节相同，另 7 局的物理初态相同但首帧指纹不同。Fast-RUA 用过 LIBERO 训练。在这些任务上不能将其解释为对训练未见环境的零样本验证。",
        comparison,
        "### 统一入口通用 27B 的实际覆盖部分"
        if total is None
        else "### 统一入口通用 27B 的五套完整结果",
    ]
    rows = []
    for code, label in SUITES.items():
        section = "libero_90" if code == "libero_90" else "primary"
        row = main["groups"][section]["observed"]["by_suite"][code]["total"]
        assert row["n"] == main["counts"][code]["episodes"]
        rows.append((label, row))
    if main["groups"]["primary"]["full"]:
        rows.append(("前四套合计", main["groups"]["primary"]["observed"]["total"]))
    if main["total"] is not None:
        rows.append(("五套合计", main["total"]))
    contents += [
        table(rows),
        "原生取最后一步的环境判分。严格通过还要求最后 10 步持续达标、局部证据支持完成且其他物体未被错动超过 15 mm。误报和错动可能重叠。开发中重复出现的 8 个初态只计一次。原协议上限 520 步，原始指令、初态和任务判分来自 LIBERO。另有[指定能力的 Object 专项](coverage/RESULTS.md)，它不能代替上面的自主选择成绩。",
        stages(actors["27b"], main),
        "覆盖明细（本地 §unified/coverage.json§） · [跨模型、重新选择和分题结果](unified/RESULTS.md) · [按键和动作参数](unified/desk/RESULTS.md) · [独立观察与续做](unified/inspector/revisit/RESULTS.md) · [自主纠错录像](unified/inspector/revisit/example/recovery.mp4)",
        "## RoboDojo",
        "### 按指令叠积木",
    ]
    lineup = []
    for name, group in d["families"].items():
        model, controller = name.split("-", 1)
        for r in group["runs"].values():
            if r["task"] != "stack_blocks_by_language":
                continue
            desc = {"AgentRUA": "原控制器", "AgentFeedback": "增加执行反馈"}[controller]
            lineup.append(
                (
                    r["seed"],
                    model,
                    controller,
                    f"| {MODELS[model]} | {desc} | {r['seed']} | {pct(r['native'], r['observed'])} | {r['mean_score']:.1f} |",
                )
            )
    contents.append(
        "\n".join(
            [
                "| 部署 | 版本 | 种子 | 原生完整成功 | 平均进度分 / 100 |",
                "|---|---|---:|---:|---:|",
            ]
            + [
                row[-1]
                for row in sorted(
                    lineup, key=lambda r: (r[0], r[1] != "4b", r[2] != "AgentRUA")
                )
            ]
        )
    )
    contents.append(
        "种子 0 含 5 个开发用布局。后 45 局通用 27B 为 30/45，通用 4B 为 19/45。27B 首批有服务中断与配置变化。各部署、种子和控制器分开报告。平均进度分含部分得分，不等于成功率。"
    )
    ordered = completed_ordered(robot)
    if ordered:
        contents.append(
            f"通用 27B 原控制器的三组布局合计通过 {pct(*ordered)}。这是单项任务的描述性汇总，包含上面列出的开发布局和首批运行条件变化。反馈版只在相同种子的布局内与原版配对。"
        )
    paired = replication["complete"]
    wins = paired["counts"]
    cost = replication["all_costs"]
    contents.append(
        f"种子 1 和 2 的 [27B 同布局对照](dojo/PAIRED.md#27b-在第三批布局上的结果)共 {paired['n']} 对。"
        f"原版成功 {pct(paired['left'], paired['n'])}，反馈版成功 {pct(paired['right'], paired['n'])}，"
        f"挽回 {wins['gained']} 局，退步 {wins['lost']} 局。"
        f"每回合耗时中位数从 {cost['original']['median_s']:.1f} 秒增加到 {cost['feedback']['median_s']:.1f} 秒。"
        f"这两个种子的布局互不重复，同一布局的首帧仍有渲染差异。"
    )
    other_tasks = sorted(
        (
            r
            for r in robot["runs"].values()
            if r["task"] != "stack_blocks_by_language"
            and r["aligned"]
            and r["observed"] > 1
        ),
        key=lambda r: (r["task"], r["seed"]),
    )
    if other_tasks:
        rows = [
            "### 其他做过多局的任务",
            "",
            "通用 27B 原控制器，每行给出实际执行的布局。基础任务做满 50 局也可能只覆盖该种子官方配额的一半。单布局结果计入下方抽测，同一局不重复计数。",
            "",
            "| 任务 | 种子 | 原生完整成功 | 平均进度分 / 100 |",
            "|---|---:|---:|---:|",
        ]
        for task in other_tasks:
            rows.append(
                f"| `{task['task']}` | {task['seed']} | {pct(task['native'], task['observed'])} | {task['mean_score']:.1f} |"
            )
        contents.append("\n".join(rows))

    if robot["unaligned"]:
        dropped = robot["native_positions"] - robot["eligible_positions"]
        unmatched = sorted(
            robot["unaligned"].values(), key=lambda q: (q["task"], q["seed"])
        )
        assert sum(v["positions"] for v in unmatched) == dropped
        contents.append(
            f"### 单列的环境或记录问题\n\n原生文件在配额内返回了 {robot['native_positions']:,} 条判分。其中 {dropped} 条无法与策略回合一一对应，保留判分，单列原因。上方实测覆盖和下方首布局抽测只计可核对的回合。"
        )
        for v in unmatched:
            before = v["policy_episodes"] == 0
            errors = [x.get("error", "") for x in v["results"]]
            if before and all(
                "SingleClothPrim is no longer available" in m for m in errors
            ):
                cause = "模拟器已移除布料接口，未向策略提供首帧。"
            elif before and all(
                "add_pbd_particle_material()" in m
                and "unexpected keyword argument 'drag'" in m
                for m in errors
            ):
                cause = "模拟器的流体材料接口不再接受 drag 参数，未向策略提供首帧。"
            elif before:
                cause = "没有策略回合。"
            else:
                cause = "未能唯一对应策略回合。"
            contents.append(
                f"- §{v['task']}§，种子 {v['seed']}，原生记录 {sum(r['success'] for r in v['results'])}/{len(v['results'])}。{cause}"
            )
    initial = robot["initial_layout"]
    if initial["n"] > 1:
        contents.append(
            f"### 任务覆盖抽测\n\n取每道已测任务在种子 0 的基础版本首布局，共 {initial['n']} 道，原生成功 {pct(initial['native'], initial['n'])}。各题只有一个布局，包含开发阶段接触的叠积木场景。结果只能用于定位能力缺口。"
        )
        winners = [k for k, v in initial["tasks"].items() if v["success"]]
        if winners:
            contents.append(
                "首布局通过的任务有 " + "、".join(f"§{k}§" for k in winners) + "。"
            )
    contents += [
        "官方评测按三组种子计算。每组 30 个普通任务各取 50 局，12 个泛化任务各要求基础布局与随机变体各 25 局。只跑基础版 50 局最多填补其中 25 个位置。查看[覆盖口径](dojo/range/RESULTS.md)、逐项明细（本地 §dojo/range/coverage.json§）、[原生结果](dojo/RESULTS.md)、[执行反馈](dojo/PAIRED.md)和[途中改口](dojo/dialog/RESULTS.md)。",
        manipulation(extra),
        "## 新进展与适用边界",
        "- [语言与视频反馈](stream/DESIGN.md)涵盖 Skydive、PyRUA 与 Fast-RUA 的方法差异。[按键控制台](stream/CONSOLE.md)可以本机试验。[语音交互](voice/RESULTS.md)把暂停和真正理解改口分开计时。可看[改对目标](voice/example/redirect.mp4)和[放错后误报](voice/example/mistake.mp4)。"
        + "\n- [先移动参照物再对齐](sequence/RESULTS.md)检查移位、改口和执行顺序。[动作前复核物体](affordance/palette/focus/RESULTS.md)用旧记录分别统计误动减少和成功损失。"
        "\n- [旧帧替换](unified/desk/observe/updates/RESULTS.md)记录指令到请求就绪的耗时。它不包含推理或手臂启动。[局部观测](dojo/parallax/RESULTS.md)和[失手重抓](dojo/regrasp/RESULTS.md)检查是否真的夹住。"
        + "\n- [轮廓对齐](slide/RESULTS.md)在独立桌面仿真中检查接触后重测。[并排回放](slide/example/alignment.mp4)展示位置与角度判据为何要分开。"
        + "\n- [实时撤回](slide/moving/RESULTS.md)比较物体被扰动时的下压时机。[单相机接触](slide/oblique/RESULTS.md)使用斜视彩色图重建轮廓。这两项是独立的物理实验。[异步改口](dojo/duplex/RESULTS.md)则在 RoboDojo 的机械臂回撤过程中改换指令。"
        + "\n- [局部遮挡后改口](dojo/rebind/fragments/RESULTS.md)核对前后画面是否指向同一物体。[双指推移](dojo/glide/RESULTS.md)区分仿真接触预测、腕部实测和任务最终得分。"
        + "\n- [参照物移动后对齐](relative/RESULTS.md)检验动作执行中更新三维测量。[听到改口](relative/amend/RESULTS.md)、[指令先于运动](relative/compass/RESULTS.md)和[语音期间的多次运动](relative/echo/RESULTS.md)分别检查改动范围、未来证据和对动作顺序的理解。可看[同一句改口下的两种落点](relative/echo/example/order.mp4)，以及[发动作前再次检查插话](relative/echo/latch/RESULTS.md)和[相机等待时手臂的实际位移](relative/echo/tick/RESULTS.md)。"
        + "\n- [多角度复核](unified/inspector/RESULTS.md)可以减少误报，也会错过做对的任务。[收窄纠错条件](unified/inspector/revisit/scope/RESULTS.md)用已保存分支作事后比较。两种结果都不能混进统一入口成绩。",
        "本页主组数据由[核对程序](../../scripts/report_rua_progress.py)从已保存的原生回合重算。持有完整本地档案时，可在仓库根目录执行 §python3 -BS scripts/report_rua_progress.py§。环境限制与后续入口见[交接说明](HANDOFF_5090.md#本机进展)。",
    ]
    return ("\n\n".join(contents) + "\n").replace("§", chr(96))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output", type=Path, default=DOC / "PROGRESS.md")
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()
    body = summary(*get(DOC))
    if a.write:
        with a.output.open("x", encoding="utf8") as f:
            f.write(body)
    assert a.output.read_text(encoding="utf8") == body
    print("Verified benchmark totals and the distinction between coverage and success.")
