# G1 Harness 离线验证记录

本次验证在 WSL Ubuntu 上使用 G1 的 CPython 3.10.22 和 RPent 的 CPython 3.12.16。全部实验使用临时本地服务、模拟执行器或合成帧，未连接真实机器人、相机、外部模型和 SAM3 服务。原生工具的接口测试使用替身。没有下发硬件命令。

[使用说明与复现命令](../../docs/FAST_RUA.md) · [打开交互式报告](harness-report.html)

## 验证范围

| 检查 | 结果 | 可以确认的内容 |
|---|---|---|
| G1 重点回归 | 86 通过，另有 36 个子测试通过 | 三维测量、角色绑定、决策汇总与目标评分、原 RGB-D、运行时、记忆与 CLI、轨迹、视频 |
| G1 全量 `pytest -q tests` | 207 通过，82 失败，15 个设置错误，1 跳过。另有 60 个子测试通过 | 97 个失败或错误均在读取历史样本时出现 `FileNotFoundError`。与先前测试记录逐项比较，没有新增失败用例。两次环境的解释器和 FFmpeg 配置不同，未据此估算性能收益 |
| RPent 的 G1、planner、cli、evaluation 和 tools 单元测试 | 377 通过，2 失败 | 按运行器流程在临时目录初始化日志。两个原生子进程测试均缺少同一份历史初始状态 |
| G1 静态检查 | 本次 21 个 Python 文件的 Ruff F、E9 检查通过 | 范围包括源码、测试、实验脚本和报告生成脚本 |
| RPent 静态检查 | 6 个 Python 文件格式检查通过，Ruff 报 1 项 `CPY001` | `robots/g1/metrics.py` 缺少项目版权头 |
| HTML 本地浏览 | 通过 | 1100、736、330 像素视口，浅色和深色显示，4 个面板、11 个指标、P50 / P95 和明细展开。没有脚本异常 |

重点回归属于全量测试的一部分。子测试和重点回归均不重复累计。未补造历史输入，也未把缺数据的用例标记为成功。

## 正式实验数据

| 数据 | 核对结果 |
|---|---|
| [角色绑定](role_binding.json) | 7 个条件 × 20 个布局 × 2 种策略，共 280 次。随机换名、显式多物体选择的角色策略均为 20/20 通过 |
| [跨帧感知](perception.json) | 11 个条件 × 10 次。原地替换成同外观物体时，10 次仍返回唯一候选，不能据此证明身份 |
| [RGB-D 工具](rgbd_tools.json) | 5 条调用路径各 20 次。组合查询与拆分查询逐次核对相对位置，复跑使用不同临时目录，保留首份正式计时 |
| [决策分组](decision_trials/comparison.json) | 7 个条件各 3 次，21 个不同的运行 ID、57 次本地 API 请求、18 次已接纳模拟执行、144 条模拟命令 |
| [独立重算](verified_summary.json) | 21 份归档与对应运行目录中的单次报告逐份一致。按实验条件对齐顺序并保留六位小数，重算结果与正式分组一致 |
| [目标复核](decision_trials/goal_evaluation.json) | 用任务与场景独立确定预期的物体、容器，复核上述 21 次运行。没有额外执行动作 |
| [多物体选择对照](selection_trials/comparison.json) | 另做 4 个条件各 3 次，共 12 次模拟抓放、36 次脚本请求、108 条模拟命令。全部完成动作，3 次选对，9 次故意误选均被识别 |

决策实验中，15 次模拟任务有完成和验证证据，3 次夹空在搬运前中止，3 次未注册目标在执行前拒绝。故障条件有意改变成功机会，不能合并解释为任务成功率。每组仅 3 次，P95 对应样本最大值。请求由脚本预设，token 为占位值。模型能力、真实推理延迟、物理成功率和新类别识别均未经此实验验证。

本目录下 `decisions/`、`comparison/` 和 `ablation/` 为开发期间的试跑。决策对照仅统计 `decision_trials/`，选择评分对照仅统计 `selection_trials/`，二者没有合并。HTML 里的验证列采用执行器口径，任务选择结果以各自 JSON 中的 `requested_goal` 为准。

## 缺少的历史样本

下表按 G1 全量测试每个失败或错误遇到的首个缺失路径计数。`runs/` 下 78 项，`data/` 下 19 项。路径相对于项目根目录。恢复这些文件后，部分用例仍可能需要它们引用的图像、深度或轨迹。

| 缺失文件 | 受影响的 G1 用例数 |
|---|---:|
| `runs/left_bread_to_green_box_20261026_152718/initial_state.json` | 41 |
| `runs/g1_eraser_round2_20261109/preflight.json` | 15 |
| `data/20261105_134008_subtask_01_marker_continuous_a6d3cc/execution/start.json` | 6 |
| `runs/g1_desk_retry_20261106/current_closed_contact/packets.json` | 5 |
| `runs/left_bread_green_box_20261029_repeat_1127/initial_state.json` | 5 |
| `data/20261105_102135_subtask_01_marker_566a93/execution/initial.json` | 3 |
| `runs/left_bread_green_box_20261029_optimized_v1/initial_state.json` | 3 |
| `data/20261105_135358_subtask_01_marker_agent_7f93c5/execution/initial.json` | 2 |
| `data/20261105_165422_subtask_01_marker_rgbd_trial/execution/precontact_rgbd.json` | 2 |
| `data/20261109_174321_subtasks_01_02_combined/subtask_01_marker/task_result.json` | 2 |
| `runs/g1_desk_marker_20261104_optimized_01/trial/initial.json` | 2 |
| `runs/g1_pair_20261109/near_contact_regression_packet.json` | 2 |
| `runs/left_bread_green_box_20261029_randomized_1558/initial_state.json` | 2 |
| `data/20261105_102135_subtask_01_marker_566a93/execution/precontact.json` | 1 |
| `data/20261105_165422_subtask_01_marker_rgbd_trial/continuation_170434/execution/held_rgbd.json` | 1 |
| `data/20261106_112729_subtask_01_marker_adaptive/execution/initial.json` | 1 |
| `data/20261109_174321_subtasks_01_02_combined/native/rgbd/hand_left_rgbd_d1542ff7003446aba2c108ec0a290a1d.json` | 1 |
| `runs/g1_desk_marker_20261104_optimized_01/inspection.json` | 1 |
| `runs/g1_marker_adaptive_20261105/current_initial/snapshot.json` | 1 |
| `runs/left_bread_green_box_20261030_scene_v2_1057/initial_state.json` | 1 |

另有 1 项因缺少 `runs/g1_desk_retry_20261106/restored_initial.json` 跳过，未计入上表。

RPent 的以下两项依赖 `runs/left_bread_to_green_box_20261026_152718/initial_state.json`，未计入 G1 的 41 项。

- `test_direct_native_tools_without_geometry_through_subprocess`
- `test_native_readonly_rejects_direct_actions_and_invalid_arguments`

应从项目授权的原始备份恢复对应目录及引用文件，确认记录与设备、版本匹配后复跑。不能用模拟状态替代原始记录来验证这些历史回归。
