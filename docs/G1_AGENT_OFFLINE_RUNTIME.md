# G1 Agent 离线执行框架（首版历史记录）

本文记录首版状态；当前 G1 后端和 RPent 集成见 [当前实现说明](G1_AGENT_INTEGRATION_20261027.md)。下文的“未接入”描述仅适用于首版，原有验收结果保留。

2026-10-27。首版已实现并通过离线测试。本轮没有连接、订阅或控制机器人，也没有调用模型 API。

现在可以用一个常驻进程接受任务、准备计划并连续执行完整的模拟抓放。正常阶段之间不需要 GPT 再次调用工具。**当前唯一可启动的后端是 MockBackend；这不表示真机抓放已经就绪。**

## 实现与边界

| 模块 | 已实现 | 后续接入 |
| --- | --- | --- |
| `agent_policy.py` | 已解析任务意图 → 技能与当前对象 ID；确定性示例策略 | GPT / RPent 自然语言策略；当前没有运行中的 GPT 策略循环 |
| `agent_tool.py` | 固定工具、JSON Schema、参数检查、结构化错误 | RPent Toolkit 包装；未安装或修改 RPent |
| `agent_skill.py` | 本地抓放状态机、前置依赖、结果判据、有限次数复采样 | 真实抓持、承托、稳定放置检测器 |
| `agent_runtime.py` | 单一命令线程、异步队列、取消、去重、SQLite 事件与状态、重启处理 | 真实设备控制权与停止行为验证 |
| `agent_backend.py` | 后端协议、常驻模拟世界、故障注入 | 常驻 DDS、相机和控制器；没有可启用的硬件适配器 |
| `agent_contracts.py` | WorldState、时间/序号、场景与机器人修订号、模型/相机/TCP 身份、计划与任务类型 | 时间对齐的真实世界状态、位姿和不确定度 |
| `agent_trajectory.py` | 本地多维 C2 插值、途经点速度衔接、各维速度/加速度/jerk 上界 | G1 IK、连续关节解、整臂/工具/持物/环境碰撞规划与轨迹跟踪 |
| `agent_memory.py` | Episode 导出、候选配方、失败案例、来源哈希、验证范围筛选、时延统计 | 独立回归评估和验证版本发布 |

这些模块是软件职责，不是四个串行推理的模型。现有 SDK、机器人配置和右夹爪入口沿用原代码。

```mermaid
flowchart TD
    I[任务意图 / 后续 GPT 策略] --> T[固定工具接口]
    T --> R[常驻 Runtime 与唯一命令线程]
    R --> S[本地抓放状态机]
    S --> B[当前：模拟后端]
    B --> F[模拟反馈与结果判据]
    F --> S
    R --> E[持久化事件与状态]
    E --> U[界面事件订阅]
    E --> M[离线候选经验]
    M --> T
```

## 运行

从项目根目录执行。下列新入口全部离线，不能通过增加 `--execute` 等参数启用机器人。

```bash
# 完整模拟抓放，保存计划、Episode、时延和候选经验
bash scripts/g1.sh agent-demo

# 从文件读取已解析的语义任务
bash scripts/g1.sh agent-demo \
  --data-dir runs/agent_offline_20261027 \
  --intent docs/examples/bread_task_intent.json

# 常驻 JSONL 服务，直到输入关闭
bash scripts/g1.sh agent-serve --data-dir runs/agent_service_mock

# 将已标注的历史任务导入同一服务的候选经验目录
bash scripts/g1.sh agent-memory-import \
  --episode docs/examples/bread_demonstration_20261026.json \
  --memory-dir runs/agent_service_mock/memory

# 抓空故障注入：预期退出码 2，禁止后续搬运
bash scripts/g1.sh agent-demo --fault grasp_miss
```

完整模拟流程为：张爪与接近 → 闭爪与确认抓持 → 抬升搬运 → 放置与确认支撑 → 释放 → 撤离与确认结果 → 返回捕获的初始位置和夹爪状态。示例启用返回，共 7 个阶段、9 个动作；`return_to_start=false` 时省略返回阶段。

模拟面包、盒子、TCP 和夹爪检测结果均为测试数据。模拟使用三维位置，不求 G1 七关节解，也不控制末端朝向。默认加速执行，`--action-delay` 仅增加每个模拟动作的墙钟延迟，用于测试异步状态和取消，不能作为真机速度参数。

## 工具与事件

工具定义见 `agent_tool.TOOL_SCHEMAS`。

| 工具 | 返回内容 |
| --- | --- |
| `list_skills` | 技能版本和实际验证范围 |
| `observe_scene` | 观测 ID、对象、状态、坐标系、模型/标定身份和时间 |
| `prepare_skill` | 绑定观测的计划 ID、动作和轨迹摘要；不执行动作 |
| `start_skill` | 接收 `plan_id` 和 `request_id`，返回执行 ID；在后台本地推进 |
| `get_task_status` | 持久化状态；查询不执行动作 |
| `cancel_task` | 请求取消；终态才包含停止确认结果 |
| `wait_for_events` | 本地条件变量订阅，供程序/界面使用，无需模型轮询 |
| `search_memory` | 按技能和范围检索候选，保留来源及适用身份 |

JSONL 服务先输出 `ready`，然后每行接受一个 JSON 请求。例如：

```json
{"id":"observe-1","tool":"observe_scene","arguments":{}}
```

使用返回的真实观测 ID 准备计划。以下 JSON 为方便阅读而展开，传给服务时应压为一行：

```json
{
  "id": "prepare-1",
  "tool": "prepare_skill",
  "arguments": {
    "skill_id": "pick_and_place.left.v1",
    "object_id": "bread",
    "target_id": "green_box",
    "observation_id": "obs_REPLACE_WITH_RETURNED_ID",
    "constraints": {
      "allowed_parts": ["left_arm", "left_gripper"],
      "return_to_start": true
    }
  }
}
```

随后以实际计划 ID 调用 `start_skill`。RPC `id` 是单次请求的关联 ID，`request_id` 才是执行去重键。

响应为 `{"type":"response","id":"...","ok":true,"result":{...}}`；输入错误返回 `ok=false` 和带代码的错误。服务主动输出 `{"type":"event","event":{...}}`。响应与事件可以交错，调用方按 `type`、RPC `id`、`execution_id`、事件 `seq` 分流。

服务重启时可重放保存的事件供界面重建，界面用 `seq` 去重；这不重放动作。输入 EOF 会关闭服务并取消剩余模拟任务，因此发完启动请求后要保持管道连接。

事件区分 `command_requested`、`command_sent`、`command_returned`、`target_reached`、`grasp_verified`、`object_supported`、`release_verified`、`task_verified` 与终态。命令返回不代表抓放成功；本轮结果判据仍来自模拟反馈。

首版的有限恢复只重新读取最多 5 次结果证据，不自动重复抓取或重放运动。失败、取消时不自动松爪。返回初始状态是任务可选的末尾阶段，不是失败后的隐式复位。

## 一致性与中断

同一 `request_id + plan_id` 重试返回原执行 ID。同一请求 ID 换计划、同一计划换请求 ID 都不能重复执行。

计划绑定准备时的机器人状态、场景、对象几何和标定身份。真正出队时重新读取当前状态并检查绑定和有效期，过期或变化的计划不派发。当前仅注册左臂/左夹爪技能；其他部件需要相应技能。没有增加人工逐段复核、整机报警拦截或独立复位预检。

SQLite 以事务和同步持久化保存请求、任务、计划摘要与事件。同一数据目录只允许一个 Runtime。这是模拟服务的目录所有权约束，不能代替未来真实设备的多客户端控制权仲裁。

正常关闭请求取消，由命令线程记录停止结果。强杀后，未完成任务在重启时变为 `interrupted`，旧请求 ID 仍被占用，不自动续发。原进程没有记录停止确认时保留未知，恢复需要新观测与新计划。

如果连终态事件都无法持久化，运行器通知订阅者并拒绝新任务；数据库可能仍是 `running`，不能视为成功，重启时按中断处理。

## 连续轨迹

插值器使用五次多项式，在可连续通过的途经点共享速度和加速度。任务段起终点保持零速度/加速度；反向或无法保持切向连续的途经点仍可停靠。以导数的 Bernstein 系数上界选择时间尺度，约束每一维的速度、加速度和 jerk。

**这里不做 IK、碰撞判断或接触规划。** 模拟坐标限制不是 G1 物理限制，摘要明确保留 `collision_checked=false`。后续需要真实可行的关节路径，并检查插值后路径和停止行为。

当前 Python 线程是任务/动作调度器，不是已验证的实时伺服线程。真实高频跟踪不能把同步写盘或模型请求放进每个伺服周期。

## 经验产物

每次完整模拟任务保存：

```text
<data-dir>/runtime.sqlite3
<data-dir>/<execution-id>/plan.json
<data-dir>/<execution-id>/episode.json
<data-dir>/<execution-id>/timing.json
<data-dir>/<execution-id>/report.json
<data-dir>/memory/candidate_<content-hash>.json
```

历史面包任务已标注在 `docs/examples/bread_demonstration_20261026.json`：保留来源哈希、人工“先左再下”的适用范围、左肩到位超时、停止后继续收敛、夹爪稳定判据问题。缺乏独立证据的抓持/承托状态仍是未知，没有从最终成功反推全部中间动作成功。

候选产物包含阶段依赖、失败案例、模型/标定身份、人工干预、来源与时延。历史绝对坐标不复制为可执行轨迹。导入始终得到 `status=candidate`、`hardware_execution_ready=false`、`physical_validation_trials=0`，不会自动晋级。

导入器计算 Episode 文件哈希，保留源证据引用，不自动认证人工标注真实性。原示范发生过真实动作，也不等于新技能通过物理验证；验证版本发布需要独立评估流程。

## 验证与下一步

完整离线测试 **58 项通过**。覆盖原有测试，以及连续抓放、抓空、搬运中丢失抓持、未获支撑、放置失败、反馈过期/重复、故障、超时、取消、并发去重、场景/标定变化、队列失效、停止失败、强杀与重启、事件写入失败、轨迹连续性和导数限制、经验导入、JSONL 服务。

JSONL 端到端测试禁止导入 `a2d_sdk`、`cosine_bus`、`ruckig`、`openai`，并使网络 socket 构造失败；仍成功完成任务与事件推送。现有夹爪测试使用假 DDS，API 配置测试使用临时虚构凭据。

```bash
PYTHONDONTWRITEBYTECODE=1 \
PYTHONPATH=src:vendor/python \
PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION=python \
.venv/bin/python -B -m unittest discover -s tests -v
```

本次最终示例记录于 `runs/agent_offline_20261027/exec_76c004359e1b4b209dd16123eff2e862/`：7 个阶段、9 个模拟动作完成，模型请求数为 0。阶段衔接最大/P95 为 0.03349 秒；含本地判据处理的动作间隔最大/P95 为 0.23332 秒；执行墙钟约 1.914 秒，模拟虚拟轨迹时长约 46.13 秒。

这些是模拟调度数据，不能换算成真机加速倍数或成功率。机制已能验证，真实速度仍要在硬件、定位、标定、规划、检测器接入后测量。

后续接入顺序：真实状态缓存与时钟合同 → 有限动作/停止后端 → 相机与安装 TCP 核对 → 目标定位与整臂规划 → 抓持/支撑/放置检测 → 外接 GPT / RPent。每项记录具体版本与验收范围，本轮没有启用硬件测试入口。
