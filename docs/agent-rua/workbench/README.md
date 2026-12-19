# Agent-RUA 操作台

[启动后的首页](http://127.0.0.1:18749/) · [单爪练习](http://127.0.0.1:18749/#home/Practice) · [第六阶段回放](http://127.0.0.1:18749/#replay/clarified-held-27b.25) · [榜单对照](http://127.0.0.1:18749/#scores) · [下滑实验](http://127.0.0.1:18749/#scores/probe) · [差距分析与下一步](GAP.md)

在同一个入口选择任务、看相机、写 Python、观察动作、结束判分，再回看记录。双臂原生操作页复用 [HexaFuture/SkyRUA 9001bff](https://github.com/HexaFuture/SkyRUA/tree/9001bffa68fed6a77edb6bc1f160d4d0c47912e9) 的前端。Agent-RUA 的任务大厅、本机练习、逐帧审计、滑移实验和榜单核算在本项目中实现。

![本地单夹爪操作页，三视角、取点、状态、代码和执行记录](screens/console.png)

| 想做什么 | 需要准备 | 能得到什么 |
|---|---|---|
| 看 42 个题的要求、核分、回看第六阶段 | Python 3.11 或更高版本，带 H.264 的浏览器 | 中文摘要、原英文、217 份记录，允许按相机和动作查看 |
| 立即操作本地机械夹爪 | Python 3.12 环境，MuJoCo、OpenGL 和浏览器 Python | 6 个练习，支持种子、布局、单栏、两栏、手动接管和判分 |
| 输入文字让本地模型选目标 | 仓库已校验的 4B 或 27B 推理环境 | 接入原 `rua_stream` 单夹爪控制器，允许途中更改要求 |
| 使用视频中的 RoboDojo 双臂原生任务 | Linux 上配置的 SkyRUA、Isaac Sim、RoboDojo 资产与 XPolicyLab | 由原生后端提供双臂、三相机、持久 Python、步数与官方任务代码判分 |

这四种入口用途不同。练习得分、录像、途中改变要求后的验收都不产生官方成绩。工作台没有自动加载第六阶段双臂策略，也不包含模型权重。未接入真机。请只执行可信代码。

## 快速开始

**独立转移包**　把 `Agent-RUA-Workbench.zip` 解压至新目录，保留隐藏目录 `.cache`。内含 651 段已展开的录像、浏览器解释器安装包和逐文件校验清单 `SHA256SUMS`。首次安装练习所用的 Python 依赖可能仍需联网。在 Linux 上可以先进入解压目录运行 `sha256sum -c SHA256SUMS`。只看资料可跳过安装，见下方命令。

**已有完整仓库**　单独的 `Agent-RUA-Workbench.patch` 基于 `3b6b16e`。在未应用过改动的 Git 副本先运行 `git apply --check /path/to/Agent-RUA-Workbench.patch`，确认后再运行 `git apply /path/to/Agent-RUA-Workbench.patch`。补丁不含录像缓存。独立包和本次工作区已包含改动，无需重复应用。

**Windows** 在仓库根目录双击 [Start-RUA.cmd](../../../Start-RUA.cmd)。初次使用需要 `uv` 或带 `py -3.12` 的 Python 3.12，以及依赖下载网络。脚本创建隔离环境 `.venv-workbench`，校验本地浏览器解释器并自动打开页面。如果同一工作台已在运行，再次双击会打开现有页面。命令行启动可用 `.\Start-RUA.cmd --port 18750`。默认服务只在 127.0.0.1 上监听。交互启动的服务可在启动窗口按 Ctrl+C 退出。

**只看资料** 进入仓库根目录，使用标准库就能运行以下命令。无 MuJoCo 依赖时仍可查任务、回放、看数据和连接已就绪的原生仿真后端。

```bash
python -B -S scripts/rua_board/serve.py --open
```

**Linux / 5090** 可以直接运行 [`bash Start-RUA.sh`](../../../Start-RUA.sh)。脚本默认在仓库根目录用 uv 或 Python 3.12 创建独立环境，使用 EGL。已有兼容环境可运行 `RUA_PYTHON="$PWD/.runtime/transfer/venv/bin/python" bash Start-RUA.sh`，不会向指定环境安装依赖。也可以按下面的步骤自行指定 `SIM`。

```bash
python3.12 -m venv .venv-workbench
SIM="$PWD/.venv-workbench/bin/python"
"$SIM" -m pip install -r scripts/rua_board/requirements.txt
export MUJOCO_GL=egl PYOPENGL_PLATFORM=egl OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
"$SIM" -B scripts/rua_board/prepare.py
"$SIM" -B scripts/rua_board/serve.py --port 18749
```

无图形桌面时，从看页面的电脑运行 `ssh -N -L 127.0.0.1:18749:127.0.0.1:18749 user@host`，再打开[浏览器](http://127.0.0.1:18749/)。已在 Windows 上运行同一端口时，把转发左侧端口改为 18750，浏览器也改用 18750。

原 [rua_console](../stream/CONSOLE.md) 默认仍提供 18748 的单夹爪页面。用 `python -B scripts/rua_console/console.py --workbench` 可以从原脚本进入新工作台。两者共享控制库，运行中的对局按服务进程隔离。

## 两分钟走通一局

1. 在[本地练习](http://127.0.0.1:18749/#home/Practice)选橙色方块到紫色托盘，种子 0，布局 0。点「开始任务」。
2. 相机之间可切换。移动鼠标查看像素，点大图或放大后的原图可将相机名和坐标填在光标处。取点本身不会产生动作。
3. 点「清空」后把下面第一段填入编辑器，按 Ctrl+Enter。执行记录会显示相机图和当前识别结果。每一栏各有独立 Python 变量。

```python
print(robot.task)
print(robot.state())
print(robot.regions())
robot.look('overhead', grid=True)
p = robot.to_world('overhead', (125, 202))
print(p.xyz, robot.to_pixel(p.xyz))
print(robot.goto(by=(0, 0, 0.02), dry_run=True))
```

4. 再执行下面一段。也可点 `place` 快捷按钮生成当前练习的示例。传入的是已知目标颜色，运行时从当前 RGB-D 区域重找目标，再调用已有抓取和放置技能。此步骤没有测试模型能否独立选对物体。

```python
print(robot.place('orange', 'purple'))
```

5. 成功时显示放置、其他物体、回位的分项，支持重试、换局、导出记录。用「手动」小步点动可观察反馈，用 Esc 停止当前栏，双栏可「全部停止」。停止练习代码会终止该栏解释器，重载页面或离开操作页也会丢失浏览器变量。服务保留最近的执行记录，可以从大厅「运行中」返回。需要长期保留的结果及时导出。仿真停止按钮不能用于硬件急停。

![同页左右两个独立的本地仿真](screens/two-compact.png)

- 本地代码运行于浏览器的 Pyodide Worker。`robot.image()` 返回可读形状与索引的 RGB `memoryview`。`goto` 的位置单位为米，角度为度，`dry_run` 仅验证工作空间边界，没有完整碰撞或力学证明。接口见 [robot.py](../../../scripts/rua_board/web/robot.py)。
- 单局 520 个模拟步，最近 50 个代码单元保留在内存。浏览器代码有 90 秒超时。停止和手动接管会撤销未完成的代码运行。请用「运行中」关闭闲置的对局。
- 可选的文字改口需要仓库原有的[模型及校验环境](../transfer/REPRODUCE.md)。在具备条件的 Linux 上运行 `"$SIM" -B scripts/rua_board/serve.py --model 27b`，或加 `--server /path/to/server.json` 校验已启动的服务。4B 使用 `--model 4b`。此入口沿用原控制台的选择器和停止逻辑，练习按开局目标核算，途中改口要另行验收。没有调用外部模型 API。

## 接视频里的双臂仿真

![大厅在线下可看任务分类、判分、现有回放和连接入口](screens/lobby.png)

1. 使用**专门做仿真的 SkyRUA 实例**，不要登记物理机器人。按[上游安装说明](https://github.com/HexaFuture/SkyRUA/blob/9001bffa68fed6a77edb6bc1f160d4d0c47912e9/README_zh.md#安装)准备 Linux x86_64、Landlock、RTX、RoboDojo 及资产、XPolicyLab、独立 Python 环境。上游默认的 Isaac Sim 5.1 在项目此前的 5090 环境曾于首帧前退出。[6.0.1 兼容记录](../dojo/COMPATIBILITY.md)需单独标注，尚未验证与 SkyRUA 完整对接。
2. 在 **SkyRUA 的目录** 从 `config/env.example.sh` 复制出 `config/env.sh`，填好 `ROBODOJO_ROOT` 等。使用独立的 RoboDojo 仿真副本，按上游说明应用 `scripts/robodojo-layout-ids.patch` 并校验。原生看板首次启动会给 XPolicyLab 添加 SkyRUA 策略链接。保留历史评测环境原样。
3. 运行 `bash scripts/board.sh --gpus 0 --port 28960`，只监听回环地址。若 Agent-RUA 运行在另一台电脑，先转发 `ssh -N -L 127.0.0.1:28960:127.0.0.1:28960 user@host`。
4. 在 **Agent-RUA 的目录** 运行下面的命令。若上游启用了 `--key-file`，给本服务加 `--skyrua-key-file /path/to/local-key`，不要将密钥放入网址。已有 18749 进程时可选 `--port 18750`。

```bash
python -B scripts/rua_board/serve.py --skyrua-port 28960 --open
```

5. 刷新后选题、场景、种子、布局和单局或双局。也可进入 [SkyRUA 原版大厅](http://127.0.0.1:18749/sky/)。原生 Python 使用 `left` 和 `right`，支持 `robot.look('head')`、腕图、图像测量、移动、夹爪、接触模式、等待、回位和判分。速查与提示词以原生运行页为准。提前结束会请求当前任务判分。退出工作台不会自动停止另一个进程里的 SkyRUA 原生对局，请在原生大厅关闭。

本地适配器固定访问启动指定的 127.0.0.1 端口，只转发已知仿真任务、对应对局、图片和限定操作。密钥保留在本机服务。浏览器 Python 仍能使用同源服务，工作台只适合受信任用户。以公开参赛为目标时请隔离这套含回放和成绩的研究界面。

## 回放和原始数据

普通 Git 副本已经有 217 份第六阶段终局记录、逐帧策略轨迹、71 段示例录像（65 局）。若缺相机，可从下列命令选一条补齐媒体，再重启服务。下载内容按仓库记录的 SHA-256 检查，解压后逐个视频校验。28 个视频包共约 360 MiB，另需约同等大小的展开空间。已有完整本地缓存时无需再次下载。

```bash
python -B -S scripts/rua_board/prepare.py --group clarified-held-27b
python -B -S scripts/rua_board/prepare.py --videos
python -B -S scripts/rua_board/prepare.py --videos --offline
```

`--offline` 使用缓存中的原始压缩包重新校验和展开。仅准备录像可加 `--skip-python`。默认准备 Pyodide，不下载模型或仿真资产。工作台读取 `.cache/rua-board/videos` 下的视频，若缺则回退到仓库的 `stage6/media` 示例。无视频时仍可在回放中查看可用的动作与事件。

![头部与双腕回放和逐步控制记录](screens/replay.png)

- [布局 24 · 遮挡后保护停止](http://127.0.0.1:18749/#replay/clarified-held-27b.24)和[布局 25 · 途中改成只在末尾按一次](http://127.0.0.1:18749/#replay/clarified-held-27b.25)展示了两种不同结果。可按批次、种子、已见条件、任务和结局筛选，跳转到事件和阶段，逐帧查看动作提议、提交与观测，或导出本局结构化记录。
- 帧从 0 开始。25 fps 是录像播放速度。170 个回合的帧数与策略记录条数相同，另 47 个多一张结束帧。缺失、未提交和没有采样时刻的事件保留其区别。末组保持事件以 [clarified.csv](../stage6/clarified.csv) 更正 [held.csv](../stage6/held.csv) 中缺少的两次保持，源记录不被修改。
- 独立的[夹爪下滑对照](http://127.0.0.1:18749/#scores/probe)支持 3 个物体、2 个初角、6 种条件、7 个时刻。左侧对比腕图，右侧显示物体相对手部的高度变化和编码器读数。完整说明见[设计记录](GRIP_PLAN.md)和[定量解读第 4 节](GAP.md)。这是自建单爪仿真，未给 X5 或 27B 打分。

### 两版为什么会做出不同动作

在[同场对照](http://127.0.0.1:18749/#replay/pair/0)查看 20 组同布局同指令的改口实验，左侧是 Crossing，右侧是 Clarified。每组先按布局摘要、种子、指令和验收要求配对，再用日志里首个新指令版本的观测帧作为 Δ 0。用左右方向键逐帧走，选择相机同时切换两侧。先结束的画面停在最后一帧。两个模拟进程的墙钟不相同，延迟请看各自的日志。

![相同要求下的两段录像、27B 的两个回答和各自终局](screens/pairs.png)

- [布局 0](http://127.0.0.1:18749/#replay/pair/0)点「看结果」。模型表示放回原位、不按键。旧版停在空中，新版完成放回，原位误差约 0.74 mm。
- [布局 2](http://127.0.0.1:18749/#replay/pair/2)两版都在腕图发生变化后停下，无法取得完整回答。[布局 6](http://127.0.0.1:18749/#replay/pair/6)两版都理解交换要求，后续抓取仍受倾斜风险限制。
- 「导出对照」包含配对表中的回答、选择、验收和两个回合的摘要。完整关节轨迹可点「单局」分别导出。仅有 Git 自带样片时，缺少的视角会明确标出。可分别用 `prepare.py --group crossing-held-27b` 和 `prepare.py --group clarified-held-27b` 补齐。

## 核算成绩

![榜单对照，完整成绩、旧版样本和第六阶段证据分开列出](screens/comparison.png)

在[榜单对照](http://127.0.0.1:18749/#scores)中选独立榜总分第一、独立榜成功率第一或带星混合榜总分第一。「查看失败分布」可以展开原始停止信息并前往回放。点击表中本地批次，可按种子及是否已见复查该批次。

**已有官方原生输出时**，用 [collect.py](../../../scripts/rua_board/collect.py) 将首轮结果目录整理成工作台的 CSV 和来源清单。仅供本机只读统计。将示例变量和文件名替换为本次真实冻结包及其协议清单，使用独立保存的首测目录。

```bash
python -B -S scripts/rua_board/collect.py \
  --results "$ROBODOJO_ROOT/eval_result/RoboDojo" \
  --layouts "$ROBODOJO_ROOT/Assets/Eval_Layout/RoboDojo/arx_x5" \
  --policy MyPolicy --seed 0 \
  --policy-file frozen-policy.json --protocol-file frozen-protocol.json \
  --out local-audit
```

- 输入结构为 `任务变体/策略名/arx_x5/种子_配置/时间戳/_result.json`。脚本只取指定策略、种子和 arx_x5 的四维基础题，按数值型局号排序，每个普通或随机泛化变体取前 25 局，其余取前 50 局。要求 `details` 的每局有整数 `layout_id`、布尔 `success` 和 0 到 1 的 `score`。布局来自 `种子/任务变体_布局号.json`。脚本计算布局文件、策略清单和协议清单的 SHA-256。
- 同一变体发现多个结果目录、不同配置目录名、无效记录或重复布局时拒绝合并。比官方脚本默认按时间选结果更保守。`local-audit/report.json` 包含来源、选取顺序、多余条数和缺测项。将 `local-audit/native.csv` 交给网页「核算本机成绩」。
- 本工具不会分辨文件是否真由该策略生成，无法证明没有重试、隐式选择或开发泄漏。请用官方工具留存原始数据，按[当期协议](https://robodojo-benchmark.com/leaderboard/agent-rule)独立核验。工作台没有上传或提交成绩的功能。

**没有统一目录时**，点「下载 1,700 行模板」或用以下命令。空白行未测不填。只对完整的题和维度求均值，缺任何一局均不输出总分和差值。

```bash
python -B -S scripts/rua_board/score.py --template run.csv
python -B -S scripts/rua_board/score.py --csv run.csv
```

`task` 为区分普通和随机的题名，`slot` 为该变体从 0 开始的评测次序，`scope=native`、`attempt=1`。`seed`、`policy_sha256`、`protocol_sha256` 整批相同，`layout_sha256` 来自该局布局。摘要用 64 位小写十六进制，`success` 为 0/1，`score_01` 为 0 到 1 的分数。首轮部分分可以不等于成功率。网页只通过本机回环服务处理 CSV，导出 JSON 由用户保存。

## 复验

在仓库根目录运行。最后两项需要独立的浏览器和上游测试环境。涉及 27B 的应用验证、完整 X5 仿真和硬件另计。

```bash
python -B -S scripts/rua_board/check.py
python -B -S scripts/rua_board/diagnose.py
python -B scripts/rua_board/check_practice.py --all
python -B scripts/rua_board/check_layouts.py .cache/rua-board/new-layouts.csv
python -B scripts/rua_board/grip_probe.py --out .cache/rua-board/new-hold-run
python -B scripts/rua_board/check_browser.py --channel msedge --screens .cache/rua-board/screens
python -B scripts/rua_board/check_skyrua.py /path/to/SkyRUA
```

- `check.py` 使用标准库核对分母、缺项、局号、四维聚合、引用数据、独立下滑记录、归档、媒体、访问和路由。`check_practice.py` 在真实本地模拟中调用给定目标的抓放技能，文字回执使用注入值，仅检查线路与取消。`grip_probe.py` 要求全新输出目录。
- [全布局测试](practice-layouts.csv)使用 `check_layouts.py` 离线遍历所有 900 种练习组合，跳过网络、墙钟等待和界面刷新。请选新的 CSV 路径。
- 浏览器端到端复验需另装 Playwright，使用已安装的 Edge 或 `--channel chrome`。请先准备解释器和完整的 `clarified-held-27b` 录像。另备齐 `crossing-held-27b` 后可增加 `--all-pairs` 参数，核对全部 20 组的双侧三相机视频、相对帧和末帧。检查使用随机本机端口，不影响日常对局。
- `check_skyrua.py` 在 Linux 上使用固定版本 SkyRUA 的测试环境和临时管理器，连接上游的 FakeTable。只在测试进程里为两张模拟资源卡提供充足的虚拟内存预算。使用上游管理器、Landlock 沙箱与 Python 执行进程，验证两局隔离、变量续用、取图、结束和关闭。没有启动 Isaac。
- [本次实测与限制](VALIDATION.md)列出复验环境、测试结果、数据来源、已知不一致和未验证项。榜单快照可通过 [snapshot.py](../../../scripts/rua_board/snapshot.py) 从官方数据文件、[RoboDojo d419d61](https://github.com/RoboDojo-Benchmark/RoboDojo/tree/d419d611ff7c5541be986c43e63420fa70e792c8) 和[历史发布包](../MEDIA.md#精简运行记录)指定条目重新生成。默认只比对，`--write` 才更新文件。上游结构或榜首改变时应先审阅计算口径。

## 来源

[SkyRUA 静态文件](../../../scripts/rua_board/skyrua)保留上游 [Apache-2.0](../../../scripts/rua_board/skyrua/LICENSE) 与 [NOTICE](../../../scripts/rua_board/skyrua/NOTICE)。适配服务在响应中增加独立样式与返回链接。英文任务要求来自 RoboDojo 的任务源码，保留 [MIT 许可](../../../scripts/rua_board/sources/ROBODOJO-LICENSE)，中文摘要用于读者导航。浏览器 Python 使用原版 [Pyodide 314.0.8](https://www.npmjs.com/package/pyodide/v/314.0.8)，可查[源码与许可](https://github.com/pyodide/pyodide/tree/314.0.8)。[网页内声明](http://127.0.0.1:18749/ui/credits.html)
