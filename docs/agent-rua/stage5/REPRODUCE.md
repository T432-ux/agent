# 第五阶段复验说明

[结果](RESULTS.md) · [试验登记](PLAN.md) · [逐局数据](episodes.csv) · [推理期间改口](interruptions.csv) · [放置测量](placement.csv)

## 复核已有证据

[第五阶段发布页](https://github.com/T432-ux/agent/releases/tag/agent-rua-stage5-20261217)提供[下载校验清单](https://github.com/T432-ux/agent/releases/download/agent-rua-stage5-20261217/SHA256SUMS)、复验包、精简记录和完整媒体。复核命令不调用模型，不启动仿真，也不连接硬件。仓库中可直接查看三份结果 CSV、示例录像和诊断图。只取得源码时，可以先在仓库根目录检查纯 Python 的并发保护和改指令计分。

```sh
python3 -BS tests/test_agent_pending.py
python3 -BS -m unittest discover -s tests -p 'test_agent_requests.py'
```

**首次复核**可直接下载[轻量复验包](https://github.com/T432-ux/agent/releases/download/agent-rua-stage5-20261217/agent-rua-stage5-review.zip)和[校验文件](https://github.com/T432-ux/agent/releases/download/agent-rua-stage5-20261217/agent-rua-stage5-review.zip.sha256)。包中有复验源码、所需的历史模型元数据、第五阶段文档、49 份精简记录、28 段录像和 9 张诊断图。使用 Python 3.10 或更新版本，在空目录中执行以下命令。其他阶段的资料请查看完整仓库。

```sh
sha256sum -c agent-rua-stage5-review.zip.sha256
python3 -BS -m zipfile -e agent-rua-stage5-review.zip review
cd review
```

**已取得同版源码**时，只需下载[精简记录](https://github.com/T432-ux/agent/releases/download/agent-rua-stage5-20261217/agent-rua-stage5-evidence.tar.xz)和[校验文件](https://github.com/T432-ux/agent/releases/download/agent-rua-stage5-20261217/agent-rua-stage5-evidence.tar.xz.sha256)。这 49 份记录与轻量包内的相同。已有记录时跳过解包。以下假设当前目录是压缩包所在目录，请将 `REPO` 指向检出的 `agent-rua-stage5-20261217` 仓库根目录。

```sh
REPO=/path/to/agent
sha256sum -c agent-rua-stage5-evidence.tar.xz.sha256
tar --keep-old-files -xJf agent-rua-stage5-evidence.tar.xz -C "$REPO"
cd "$REPO"
```

在复验包或仓库的根目录按以下顺序核对摘要、控制器源码、逐步事件、原生结果和三份 CSV。专用核查器和汇总器使用断言，禁止用优化模式执行。

```sh
for a in readback uncover compose requests anchor turns turns_intervention pending button_veto upright recall; do
    python3 -BS "scripts/verify_rua_$a.py" || exit 1
done
python3 -BS scripts/report_rua_stage5.py
python3 -BS scripts/report_rua_placement.py
(cd docs/agent-rua/stage5/media && sha256sum -c SHA256SUMS)
(cd docs/agent-rua/stage5/frames && sha256sum -c SHA256SUMS)
```

## 用发布的相机快照重放动作

若只想查看三视角录像，可直接下载[全部 300 段原片](https://github.com/T432-ux/agent/releases/download/agent-rua-stage5-20261217/stage5-videos.zip)并查阅[录像索引](stage5-video-index.csv)。逐帧复验需要另外下载 `stage5-cameras-01.zip` 至 `stage5-cameras-16.zip` 和 `SHA256SUMS` 到同一空目录。每个 ZIP 可独立解压，批次和片段见[相机索引](stage5-camera-index.csv)。合计 2,223 份三视角观测，共 6,669 张 RGB 图像。

下列命令从解压好的轻量复验包根目录或已补齐精简记录的仓库根目录执行。完整相机重放使用 [NumPy、SciPy、Pillow、OpenCV 和 MuJoCo 的 Python 包](requirements-replay.txt)，用其中的几何和运动规划代码重建控制动作。无需启动 Isaac Sim 或模型服务。在 Linux x86-64 上用 Python 3.10 建立独立环境，安装依赖会访问包索引。已有这些库时可直接使用对应的 Python。

```sh
python3.10 -m venv .venv-replay
.venv-replay/bin/python -m pip install -r docs/agent-rua/stage5/requirements-replay.txt
```

将 `DOWNLOADS` 设为下载目录的绝对路径。以下校验、解压和重放步骤可离线执行。

```sh
DOWNLOADS=/path/to/downloads
(
    cd "$DOWNLOADS" || exit 1
    grep '  stage5-cameras-[0-9][0-9]\.zip$' SHA256SUMS | sha256sum -c - || exit 1
    for part in stage5-cameras-??.zip; do
        python3 -BS -m zipfile -e "$part" . || exit 1
    done
) || exit 1
.venv-replay/bin/python -B scripts/report_rua_stage5.py --cameras "$DOWNLOADS/stage5-cameras"
```

相机重放使用已归档的模型答复，核对输入画面、模型请求、控制动作和逐局判分。对未交给策略的 1 次重置异常，公开入口核对归档证据，原始控制台日志留在本机。输出首行会说明这一区别。末尾应分别显示常规 88 局和 1 次重置异常，以及单列的 12 局并发干预。

## 本机原始记录的附加检查

原始记录位于这台机器的 `runs/rua-stage5.lYxxlWdm`，采用本轮专用输出根目录。还保留了本机隔离的 RoboDojo 原生输出树与运行编号。完整回放需已有的仿真客户端 Python、NumPy、OpenCV 和原始三路相机记录。下列命令额外重放控制动作、逐帧复原模型请求、验证模型答复与实际传感器输入的对应关系，再核对同图选择和边缘诊断。模型答复来自已保存记录。

```sh
K="$PWD/runs/rua-stage5.lYxxlWdm"
D="$PWD/docs/agent-rua/stage5"
SIM="$PWD/.runtime/transfer/venv/bin/python"
"$SIM" -B scripts/report_rua_stage5.py --local "$K"
"$SIM" -B scripts/report_rua_placement.py --check-routes
"$SIM" -B scripts/probe_rua_options.py --source "$K/compose-new-27b" --report "$D/options-probe"
python3 -BS scripts/probe_rua_effects.py --source "$D/options-probe" --report "$D/effects-probe"
"$SIM" -B scripts/probe_rua_choices.py --local "$K/compose-new-27b" --source "$D/options-probe" --report "$D/choices-probe"
for a in turns priority; do
    python3 -BS "scripts/probe_rua_$a.py" --source "$D/options-probe" --views "$D/choices-probe" --report "$D/$a-probe"
done
"$SIM" -B scripts/probe_rua_visible_arc.py --local "$K"
"$SIM" -B -m unittest discover -s tests -p 'test_agent*.py'
```

主实验原生结果沿用 RoboDojo 的 `_result.json`。只改变用户指令的实验用仿真端独立保存的物体位姿和开关行程验收。旧任务分数只作追溯。并发实验以单调时钟检查新事件是否落在真实推理期间，核对实际下发动作，并且去掉没有推进物理时间的重复采样。录像按每秒 25 帧播放，不包含同步等待模型的墙钟时间。

## 如需重建同一实验

以下是**另开试验**的办法。重新执行会产生新的候选和录像。同一布局复测仍然算已见。复验已有结果时无需执行本节。

本轮在 [Isaac Sim 6.0.1 兼容安装](../dojo/COMPATIBILITY.md)运行，沿用[原生环境准备](../dojo/REPRODUCE.md)、[离线材质](../dojo/MATERIALS.md)、[本机资产](../dojo/range/RESULTS.md)和已验签的 Qwen3.8-27B Q4_K_M。前 18 层在 CPU。只有一台模拟机器人、一路模型服务。策略不取得仿真真值。脚本要求本机已完成许可确认和环境配置，不自动接受协议，不安装权重或下载外部资产。

本机隔离副本已准备过旧适配器。在已有 AgentRUA、AgentFeedback、AgentLayout、AgentReadback 等入口的同一安装中，本轮增加以下链接。只在仿真停止时为缺少的入口建链接。保留已存在的文件，并检查目标。`check` 会验证本机目录，必要时从已经校验的完整离线副本补齐缺失布局和依赖，绝不覆盖现有文件。

```sh
policies="$PWD/.runtime/robodojo-sim/RoboDojo/XPolicyLab/policy"
for mod in uncover compose requests anchor anchor_intervention turns turns_intervention pending reentry button_veto upright recall; do
    for src in "$PWD"/scripts/rua_"$mod"/Agent*; do
        dst="$policies/$(basename "$src")"
        if [ ! -e "$dst" ] && [ ! -L "$dst" ]; then ln -s "$src" "$dst"; fi
        test "$(realpath "$dst")" = "$src" || exit 1
    done
done
out=$(mktemp -d "$PWD/runs/rua-replica.XXXXXXXX")
bash scripts/run_rua_stage5.sh check turns-new-27b "$out"
```

[启动程序](../../../scripts/run_rua_stage5.sh)只接受具名的本地分组，分别支持 `check` 和 `simulate`。前者重算协议，后者还会验证模型服务、运行评测、再核对协议和重放。已有结果目录会被拒绝。完整启动参数可在该脚本中查看。以下命令只启动对应的一个批次。

```sh
bash scripts/run_rua_stage5.sh simulate turns-new-27b "$out"
```

早期开发组按相同的登记、服务、评测、重放顺序逐一执行，后来将它们整理为上述入口。下表给出跑过的批次与各自验收方式。

| 批次名 | 入口与布局 | 用途 |
|---|---|---|
| `readback-swap-27b`、`uncover-dev-27b`、`compose-dev-27b` | 三个版本各在种子 0 执行第 0 局 | 第一次失败、复核拒绝、组合操作 |
| `compose-new-27b`、`anchor-known-27b`、`turns-known-27b` | 种子 1，0–9 | 先后开发对照，同一组布局 |
| `turns-new-27b` | 种子 2，0–9 | 锁定后的另一组布局 |
| `requests-27b`、`turns-requests-27b`、`button-veto-27b` | 种子 1，0–9 | 每版各 8 条操作和 2 条保护 |
| `turns-general-pickup-27b`、`turns-press-by-number-27b`、`turns-stack-blocks-27b` | 种子 2，各 0–2 | 同一控制器的跨任务小样本 |
| `reentry-27b` | 种子 1，0–5 | 4 条替代指令，2 次显式取消，使用 `verify_rua_pending.py` 核查 |
| `upright-27b` | 种子 1，0–6 | 6 条重新表述的要求，另加 1 条同布局同要求的抓取诊断 |
| `recall-27b` | 种子 1，0–5 | 同样的 4 条替代指令与 2 次显式取消，作废旧提案后跳过后续复核 |

## 归档与指标

每个原始组保留传感器快照、策略逐步记录、模型服务信息、协议、运行编号和日志。新布局一组的外层控制台日志丢失，详情见[记录完整性](RESULTS.md#记录完整性)。归档使用 `python3 -BS scripts/verify_rua_版本.py --local "$K" --bench "$PWD/.runtime/robodojo-sim/RoboDojo" --pack 批次名…`。多个批次必须一次列全。要独立存储新复现，用 `--report` 指定空目录，不要写入原有归档。首次创建三张表使用 `python3 -BS scripts/report_rua_stage5.py --write` 和 `python3 -BS scripts/report_rua_placement.py --write`，此后只读核对。

- `previously_seen` 按该版本启动时的实验登记。早期 Compose 首次进入种子 1 时为 0，该组后来参与了方法选择。
- `scope` 区分原生任务、替代任务与保护检查。`passed` 是对应验收结果，`claim` 是策略是否主动声称完成。仿真器可先行判成功并结束。`environment` 行记录重置不稳定而没有交给策略的布局，判分留空。
- `observed_*` 为公开观测下的过程证据。`scored_*` 只在改指令实验出现，来自独立的场景测量。`scored_press_after` 记录第几次搬放后按键。
- `first_command_ms` 从首个观测到首次下发不同于当前关节位置的命令。`first_transfer_ms` 到首个搬放事件的决策结束。未进入搬放的样本留空。`elapsed_ms` 覆盖策略的首末记录，不含模型和仿真器启动。
- `interruptions.csv` 单列并发结果。`invalidation_ms` 是用户事件回调开始到旧动作被标记作废。`old_wait_ms` 为标记后等旧调用返回的时间。`first_new_transfer_ms` 取新控制器第一次搬放命令的实际下发时间。
- `obsolete_review_calls` 和 `obsolete_review_ms` 只计已作废提案返回后才发起的复核，排除已经在运行的提案本身。`first_placed_mm` 和 `first_visual_mm` 是替换指令首个落点的独立测量与视觉估计。没有放置则留空。
- `placement.csv` 的 44 行按批次、布局和搬放次序标识，只包含有独立场景记录并产生放置测量的非并发操作。按每个动作阶段收到的第一帧观测对齐。水平距离单位为毫米。夹爪中心用公开末端姿态沿局部 X 轴前推 145 毫米，`jaw_minus_piece_z_mm` 保留高度差的正负。`--check-routes` 另用原来的 85 次抓取重建选臂，不执行动作。
- 中位数按样本中位数计算，P95 取排序后第 `ceil(0.95 × n)` 项。小组的 P95 可能就是最大值。未提供全榜、真机或训练结果。
