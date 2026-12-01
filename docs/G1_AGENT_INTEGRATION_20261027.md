# G1 常驻执行器与 RPent 集成

2026-10-28 分步控制更新：新增显式 `g1-control` 后端以及独立手臂、夹爪、STOP/SERVO 工具。使用方法和当前行为见 [G1 分步实机控制](G1_DIRECT_CONTROL.md)。以下保留原集成阶段的验收范围，其中“实机仅只读”的描述属于历史版本。

2026-10-28 更新：用户已授权真机动作；新增独立限幅腕部试验入口，并完成常驻 Skill 的首次小幅真机往返和原位 STOP 确认，见 [腕部试验记录](G1_WRIST_TRIAL_20261028.md)。下文保留 2026-10-27 的集成与只读验收范围；RPent 的真实抓放入口仍未开放。

当前版本把真实通信、反馈驱动技能、几何规划、独立结果检测、RPent 工具和经验评估接入同一执行链路。公开入口提供 `mock` 与 `g1-readonly`。本次授权仅允许读取真机，因此没有开放或执行真机动作任务。软件测试成功与物理抓放成功分别记录。

```mermaid
flowchart TD
    U[用户任务] --> P[RPent Planner / 任务策略]
    P --> T[G1Toolkit：整项技能调用]
    T --> C[持久 JSONL 客户端]
    C --> R[常驻 Runtime / SQLite / 唯一命令线程]
    R --> S[连续 Skill：到位、超时、取消、结果条件]
    S --> B[G1Backend / MockBackend]
    B --> D[持久 DDS 订阅、图像缓存]
    D --> V[本地 RGB-D 跟踪与结果检测]
    V --> S
    D --> G[显式标定、URDF FK/IK、碰撞检查]
    G --> R
    R --> E[Episode、时延、失败回归、候选经验]
    E --> T
```

`agent_policy`、`agent_tool`、`agent_skill`、`agent_memory` 是职责划分，不是四个串行调用的模型。RPent 的模型负责目标选择与异常决策；轨迹、抓放阶段和等待反馈留在本地。主工程不依赖 RPent 即可启动、观测和运行模拟技能。

## 当前实现

| 能力 | 文件 | 行为与边界 |
| --- | --- | --- |
| 持久真机连接 | `g1_transport.py`、`g1_feedback.py` | 七路状态订阅、图像缓存、名称映射、接收时效与源时间推进检查。只读连接不创建控制发布器或服务客户端。 |
| 反馈动作 | `g1_backend.py` | 关节轨迹按 20 ms 目标周期发送并检查跟踪误差、冻结、超时；夹爪按明确原始反馈区间确认到位。Python 周期不是实时保证。 |
| 连续技能 | `g1_skill.py` | 一次提交有限阶段序列，本地等到位和独立检测；取消和失败记录停止证据。没有正常阶段模型续发，也不在失败后自动松爪或复位。 |
| 标定和定位 | `g1_perception.py` | 配对 3D 点刚体标定、独立保留点误差、TCP pivot 平移估计、显式深度尺度和 RGB-D 配准条件、畸变校正与反投影。Pivot 不估计 TCP 朝向；输出始终是标定候选。 |
| 感知工作线程 | `g1_perception_worker.py` | 解码缓存 RGB/深度、按配置的 HSV 范围定位唯一候选、持续更新物体与目标、产出抓持和放置证据。多候选报歧义；适用于受控场景，不是任意物体识别模型。 |
| 完整抓放编译 | `g1_manipulation.py`、`g1_kinematics.py` | 从当前物体/盒子和显式 TCP 推导接近、抓取、30 mm 试提、搬运、放置与撤离位姿，求 IK、检查边路径及平滑后的整段路径。模型不填写毫米级坐标。 |
| 碰撞规划 | `g1_collision.py` | 读取 URDF 的 59 个基础碰撞体、SRDF 精确名称排除、附加夹爪/持物边界与环境 AABB；有界 RRT 找路。当前使用保守包围球和离散采样，会误拒绝可行路径，不提供连续碰撞证书。 |
| RPent 接入 | `integrations/RPent/robots/g1/`、`agent_client.py` | 接入 RobotSpec、Toolkit、EnvState、MemoryManager 和公开 CLI。`run_pick_place` 等完整技能终态；原生后端仅观测/预览。支持 CLI 和 Toolkit，暂不提供 Dashboard、VLA 或探索入口。 |
| 经验与评估 | `agent_memory.py` | 支持模拟与 G1 actuator Episode；按技能、模型、TCP、相机和验证范围筛选，输出阶段依赖、失败回归与时延。不会把历史绝对轨迹直接变成当前任务，也不自动发布物理已验证版本。 |

夹爪到位不等于抓住物体。抓持检测要求试提后物体与 TCP 同步运动，此后需要新鲜、持续一致的跟踪；承托需要独立、已标定的力证据；放置需要物体完整边界位于盒内、持续稳定、夹爪打开、TCP 撤离。闭爪、接近盒底、工具返回成功和模型文字都不能替代这些证据。

当前 G1 没有接入已标定的承托力源。代码允许通过独立传感器提供带标定身份与测量时刻的观测，缺失时技能等待超时，禁止继续释放。

## 使用

在 `/home/lzf/workspace` 执行：

```bash
# 完整模拟任务，始终不连接机器人
bash scripts/g1.sh agent-demo --data-dir runs/agent_demo_new

# 常驻真实订阅；不能执行任务、复位或改变模式
bash scripts/g1.sh agent-serve --backend g1-readonly \
  --data-dir runs/g1_readonly_service_new

# 有限时长的真实只读采集及离线重放
bash scripts/g1.sh g1-readonly --seconds 5 --output runs/g1_capture_new
bash scripts/g1.sh g1-replay --input runs/g1_capture_new/observations.jsonl \
  --output runs/g1_capture_new/replay.json

# 评估已有终态记录；不同验证范围分组统计
bash scripts/g1.sh agent-evaluate --episodes <episode.json> --output <evaluation.json>

# 从已测量的数据估计标定候选，完全离线
bash scripts/g1.sh g1-calibrate --method rigid --input <landmarks.json> --output <candidate.json>
bash scripts/g1.sh g1-calibrate --method pivot-tcp --input <poses.json> --output <tcp_candidate.json>
```

刚体标定输入字段是 `source_points_m`、`target_points_m`，可选 `heldout_source`、`heldout_target`，均为配对三维米制坐标。TCP 输入是至少六个不同朝向的 `base_from_link_poses`，每项为 4×4 矩阵。不能把拟合误差小或保存了参数文件理解为现场标定已通过独立验证。

JSONL `ready.tools` 给出当前后端的工具定义。原生后端增加 `get_camera_frame`、`geometry_status`、`prepare_manipulation`；`start_skill` 在入队之前被只读能力拒绝。普通观测不反复保存或传输图像，按需取图才生成原始载荷及 PNG 工件。

`--geometry <bundle.json>` 加载几何配置，结构模板见 `examples/g1_geometry.template.json`。配置中必须明确各臂 link7→TCP、完整物体范围、物体→抓取 TCP、盒子内部尺寸、夹爪目标/反馈区间、工具边界与环境障碍。空模板不会变成可执行任务。静态测量文件中的时间戳不能在启动时自动刷新成“当前观测”。

`--perception <profile.json>` 还需同一 `--geometry`。感知配置包括 `camera_geometry`（尺寸、K、畸变、基座变换、深度单位、配准状态、标定身份）、`rgb_camera`、`depth_camera`、`depth_topic`、`depth_dtype` 和 `side`。安装在机器人上的相机还需 `mount_link` / `link_from_camera`，固定外部相机使用 `fixed_external_camera=true`。每个对象的检测配置包含 HSV 范围、已测量表面到中心偏移、完整尺寸；容器还需特征到内腔中心偏移和内部尺寸。可选 `force_observation_file` 接收独立传感器原子替换的标定力观测，保留真实测量时间，不自动制造新鲜度。

当前图像配对采用本机接收时间，原始设备时间也保留。未证明 PTP 同步、曝光到关节对齐或 RGB-D 空间配准，因此目前不能将该工作线程的结果当作已验证的物理闭环检测。

## RPent 环境与边界

RPent 固定在 `a744bd5f128ebef3cb8c6736cf7cd98adff681f1` 的隔离工作树及 `gpt-g1-integration-20261027` 分支，Git 对象保存在本项目 `.repositories/RPent.git`，不依赖 `/tmp`。使用 `.venv-rpent`，机器人仍使用 `.venv`。两个环境通过 JSONL 通信，RPent 不导入原生 DDS 库，避免 NumPy/原生 ABI 混用。

```bash
# 安装集成环境的轻量依赖；不安装 VLA 权重和机器人 extras
.tools/bootstrap/bin/uv pip install --python .venv-rpent/bin/python -e 'integrations/RPent[test]'

# 查看完整参数，不启动模型或机器人
.venv-rpent/bin/rpent --robot g1 --help
```

使用 RPent 既有 Planner 的模型参数启动时，`--g1-backend mock` 只操作模拟世界；`--g1-backend g1-readonly` 只读取真机。模型凭据继续由 RPent 的既有机制处理，本次没有复制密钥或调用付费模型。已经验证的模型链路使用 localhost 脚本化模型服务，不等同于 GPT 的任务理解能力或真实抓放成功率评估。

G1 直接适配持久异步执行器，未包装成 RLinf 的逐步 Gym action/reset 环境，避免在连接时自动复位，也避免模型逐动作续发。RPent 核心仅增加显式 `requires_operator_terminal` 属性：原有真实机器人默认保持终端要求，G1 当前的 mock/只读模式不要求终端确认。增加未来真机执行模式时需重新处理该模式的操作契约。

## 验收边界

机器可读验收记录见 `reference/g1_agent_integration_validation_20261027.json`。软件回归覆盖原有框架、真实消息布局的替代传输、标定数值、真实 URDF FK/IK、完整合成抓放、缺失承托禁止释放、图像解码到检测证据，以及 RPent 的进程与工具契约。

真机只读记录在 `runs/g1_backend_readonly_20261027/`。RPent 修复后完整只读复测在 `runs/rpent_g1_readonly_verified_20261027/`：七路状态及三路图像有效，控制发布器和指令计数为零，子进程退出码 0，关闭耗时约 0.164 秒。状态订阅改用已固定版本 SDK 的非阻塞接收，由本地线程读取，先结束读取线程再删除句柄，解决原生回调清理卡住的问题。早期关闭诊断和 SIGTERM 退出记录另行保留，不算正常退出。历史抬升日志和本轮采集均做了离线重放。

主工程 85 项测试通过；RPent 相关测试 290 项通过、4 项可选环境检查跳过。未安装与本集成无关的 Torch，因此排除了 π0.5 服务测试，未运行 RPent 完整 GPU/VLA 套件。完整模拟样例推进 7 阶段、9 动作，正常阶段模型调用为 0；阶段间隙 P95 约 34 ms，包含本地验证的动作间隙 P95 约 234 ms。这些是模拟调度测量，不是真机速度。

本轮没有提供现场相机/TCP 独立测量样本、完整障碍和安装夹爪几何、有效的承托传感器标定。因此不能填出可靠的当前标定，也不能声称真实任务已可自主执行。连续技能的运动、停止、抓持/放置准确率仍需有动作授权后的真机实验；这些限制不会被导入经验、一次模拟成功或 RPent 接入自动消除。

此次缩短的是架构上的模型等待：一次规划关键位姿，一次技能调用，本地读取反馈和连续推进，模型只处理终态和异常。真实总耗时、动作间隙与成功率改善还没有实机对照数据。外部等待与模型推理的具体占比也不能从未埋点的历史空档反推。
