# 本次核验记录

2026-12-19，北京时间。基于 [T432-ux/agent 3b6b16e](https://github.com/T432-ux/agent/tree/3b6b16e4b8f8d46bc01fcd88b9bb111d98f739bb)。本次新增的是操作台、适配器和离线核验。原双臂控制器、模型参数、保护门槛、判分和历史数据保持不动。

## 能确认什么

| 范围 | 实际运行 | 结果和边界 |
|---|---|---|
| 离线记录与网页接口 | `python -B -S scripts/rua_board/check.py` | Windows 与 WSL 各 12 项通过。包括分母、分维度求均值、未测不计零、输入格式、遮挡案例、配对、视频范围读取、回环限制、独立夹持对照。 |
| 第六阶段轨迹 | `check.py`、`diagnose.py` | 217 局，共 39,117 条策略记录。逐局检查已提交指令数、提议与实际候选一致性、可用的提交与执行时间。170 局与录像等长，47 局多一张结束画面。第 25 局第 72 条提议没有提交，第 73 条进入新版本。 |
| 录像与浏览器解释器 | `python -B -S scripts/rua_board/prepare.py --offline --videos` | 校验 28 个视频包及 651 份视频的长度和 SHA-256，Pyodide 固定为 314.0.8。原生录像分头部、左右手腕三个视角。 |
| 本地前端 | `check_browser.py --channel msedge` | 在独立本机端口跑实际浏览器。覆盖 42 个任务摘要和判分原文、英中切换、取点和放大、Python 变量续用、手动、双栏、无限循环停止、真实练习判分、导出、三相机同步定位、对照切换、缺测与滑移交互。1440×900、1280×720、390×844 检查无整体横向溢出。浏览器测试未请求外部资源。 |
| 两版联动 | `check_browser.py --channel msedge --all-pairs` | 核对配对表的布局、指令与判定。遍历 20 组、左右两版共 120 段视频，检查两边各自改口前一帧、换相机和末帧。第 0 组两版均在第 72 帧收到新指令，左侧停在第 77 帧，右侧结束于第 150 帧。 |
| 有队列的本地技能 | `check_practice.py --all` | Windows 3.12.7 与 WSL 3.12.16 各 18/18。6 个目标 ×（种子 0 布局 0、种子 1 布局 7、种子 2 布局 35）。附加检查撤销旧命令、手动接管和注入的文字回执。未调用 4B 或 27B 权重。 |
| 枚举本地练习 | `check_layouts.py` | [900/900](practice-layouts.csv)，129–147 步。6 个已知目标组合 × 3 个种子 × 50 个布局。初帧通过 RGB-D 重新定位，逐步运行原有技能和限幅器，最终由独立判定检查。跳过网络、浏览器、每帧显示和墙钟等待。 |
| 自建滑移试验 | `grip_probe.py` | 36 条配对轨迹共 252 条观测。两次 Windows 测量的 CSV 哈希相同。[数据](grip/measurements.csv) · [方法](GRIP_PLAN.md)。 |
| SkyRUA | `check_skyrua.py` 和跨 WSL 浏览器联调 | 上游模拟测试夹具、真实管理器、Landlock 沙箱与独立 Python 执行进程。认证后建两局，变量互不影响，再进单局续用变量，取图、提前结束和停止均通过。没有运行 Isaac 或 X5。 |
| 计分文件 | `collect.py`、`score.py` | 用明确标明为合成的 46 份结果文件和 1,700 个临时布局贯穿目录导入、平均、差值及 CSV 回读。导出后再核算的结果一致。重复运行和缺测另有测试。没有把合成结果加入本项目实测。 |
| 样式和语法 | Ruff 0.17.8、Prettier 3.6.2、Node | 新增 Python 代码检查与格式化通过，10 个自研前端 JS 文件语法通过。未改上游静态文件。 |
| 独立转移包 | Windows 与 WSL 分别解压至临时目录并逐项核对 `SHA256SUMS` | 使用已准备的 Python 环境，离线安装浏览器运行时，检查 217 局、651 段录像、252 条夹持测量。Windows 复跑 Edge 操作，Linux 复跑标准库检查。两端都额外用新服务运行橙块到紫盘，种子 0、布局 0，均在 132 步后通过放置、旁物不动和回位检查。 |
| 源码补丁 | 临时 Git 索引 | 从 `3b6b16e` 执行 `git apply --cached --check`，应用二进制补丁后，`git write-tree` 与所选开发文件完全一致。没有改动原有索引或推送远端。 |

为避免把环境差异混入结论，本机练习使用 [CPython 3.12 的单独依赖](../../../scripts/rua_board/requirements.txt)和 MuJoCo 4.2.0。Windows 端的应用联调使用 Playwright 1.66.1 与 Edge。Linux 练习在 WSL Ubuntu 中用 EGL。上游 SkyRUA 测试用 Python 3.11.18，测试副本位于 Linux 文件系统中。对照 5090 的历史记录另用 [Python 3.10 依赖](../stage5/requirements-replay.txt)。

## 在另一台机器严格重算第六阶段

在 WSL Ubuntu 26.04.1、Ryzen 9 7940HX、CPython 3.10.22 下，使用项目指定的 NumPy 1.26.4 等版本，默认 CPU 路径下原复验程序在第一项 `upright` 的协议摘要断言停止。分项检查有 17/28 通过，另 11 项停在协议摘要。单独对比第一项的协议对象，差异集中在 `inputs/*/measured` 的 37 个浮点数。最大绝对差为偏航角的约 5.77 × 10⁻¹⁵ rad。图片、源码摘要及其他字段相同。

只为这条复验命令指定兼容计算路径，第一项差异降为 0，原脚本的 **28 项诊断、结果汇总、媒体索引和媒体示例均通过**。这说明默认数值路径足以影响逐字节复现，不能从中推断原工作站的 CPU 型号。未改旧断言、代码或归档。以下命令在按[第六阶段说明](../stage6/REPRODUCE.md)补齐第五阶段记录的完整仓库中执行，也可用上游第六阶段轻量复验包。操作台独立包只含工作台运行所需的子集。

```bash
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 OPENCV_FOR_THREADS_NUM=1 \
OPENBLAS_CORETYPE=Core2 \
NPY_DISABLE_CPU_FEATURES=AVX512F,AVX512_SKX,AVX512_CLX,AVX512_CNL,AVX512_ICL \
.venv-review/bin/python -B scripts/review_rua_stage6.py
```

此配置仅在本次 x86-64 上验证。没有将它写入操作台或仿真启动脚本。复验使用历史模型回答、精简轨迹和随附的无损示例图，不含另行下载全部相机原始帧后才可运行的 `--cameras` 选项。

## 已知问题和验证范围

- 第六阶段原有 `python -B -m unittest discover -s tests -p 'test_agent_stage6.py'` 在 Linux 的 63 项测试通过。`report_rua_stage6.py`、`report_rua_plans.py`、`report_rua_crossing.py`、`report_rua_clarified.py` 和 `media_rua_stage6.py --examples` 在 Linux 上通过。历史程序的路径摘要以 Linux 为准。
- 原有 `python -B -S scripts/verify_rua_handoff.py` 核对的是更早的 G1 冻结快照。当前项目基线在 `integrations/RPent/robots/g1/robot_spec.py` 已与当时清单不同，预期摘要开头为 `c986f2b4`，Git HEAD 和工作区文件都是 `8321672c`。没有为通过旧检查覆盖文件或改旧清单。
- 上游 `tests/test_board.py tests/test_manager.py tests/test_sandbox.py` 原样测试 45/47。WSL 当时的可用内存只足以让管理器报 1 个模拟资源槽，两个断言期待 2 个。在独立测试进程仅替换可用内存报告后，两项复测通过。本项目的集成测试也只给上游 FakeTable 设置两槽测试条件，生产环境的资源判断保持不变。
- 本机为 8 GiB RTX 4060 Laptop。没有 5090 的权重、完整资产或在运行的双臂服务。双臂联调还需要在目标 Linux 仿真环境核验实际相机、接触、执行、判分与显存。未测真实语音、物理机器人、当前 27B 的新评测成绩或任何榜单提交。
- 观察性统计不能识别每种停止背后的根因，也没有证明放宽任一保护是合理的。浏览器本地练习与同场景重试不能用作首轮正式成绩。当前计分资料是随包快照，不自动联网更新。

## 可复查的来源

- [SkyRUA 9001bff](https://github.com/HexaFuture/SkyRUA/tree/9001bffa68fed6a77edb6bc1f160d4d0c47912e9) 中 9 个原版看板静态文件以及 LICENSE、NOTICE 与对应 Git 对象的内容一致。RoboDojo 任务说明取自 [d419d61](https://github.com/RoboDojo-Benchmark/RoboDojo/tree/d419d611ff7c5541be986c43e63420fa70e792c8)。
- [官网部署数据](https://robodojo-benchmark.com/assets/index-QYZerLiL.js)生成于 `2026-12-17T03:58:49.473Z`，核对摘要 `72c53d4de75b93abd0eba6c320aafa01dcb4a994a5773ff67f7cf0be4e847557`。脚本读取文件中的数据，不执行下载的脚本。三套参照系统的各题分数、成功率重新按四维聚合，考虑公开小数舍入后与页面一致。
- `agent-rua-records.zip` 的 SHA-256 为 `05ab09090fc7845b1ae1d080fb126075f0959b54a8f239c93f96ee592d75bee5`。使用 `dojo/range/coverage.json` 的 27B 条目和 `sample500/dojo/summary.json` 的 8 局补充。第五阶段精简历史 `agent-rua-stage5-evidence.tar.xz` 的摘要为 `6e6308500e6a28cb0b3080befaae68944e410676b7dab2ba7d5425d82eee7c8f`。
- 完整仓库在补齐 [历史精简记录](../MEDIA.md#精简运行记录) 后可以执行 `python -B -S scripts/rua_board/snapshot.py /path/to/index-QYZerLiL.js /path/to/RoboDojo`。重新计算的快照与所附文件相同。网页可以导出该快照、失败分组和逐局轨迹。
