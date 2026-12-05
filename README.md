# GPT-6 机器人 Agent 控制：智元 G1 与天机 Gento Luna

本项目用 GPT 和 RPent 在智元 G1、天机 Gento Luna v3 680 上执行机器人任务。Agent 根据任务、图像和状态反馈选择工具，两个平台复用本地 Agent 工具接口，各自的后端负责把工具调用转换为机器人命令并返回执行结果。

| 平台 | 运行入口（相对仓库根目录） | 后端 | 使用说明 |
| --- | --- | --- | --- |
| 智元 G1 | [scripts/g1.sh](scripts/g1.sh) | `mock`、`g1-readonly`、`g1-control` | [G1 分步实机控制](docs/G1_DIRECT_CONTROL.md) |
| 天机 Gento Luna v3 680 | [gento02/scripts/rpent.sh](gento02/scripts/rpent.sh) | `gento-readonly`、`gento-control` | [天机接入与启动](gento02/docs/CONTROL.md) |

## 天机 Gento Luna v3 680

天机的机器人后端、桥接程序和机型配置位于 `gento02/`。在 `gento-readonly` 下，Agent 可读取关节与夹爪反馈、四路 GMSL 图像，以及 D435、D455 的 RGB-D 帧。在 `gento-control` 下，Agent 还可通过机器人侧 ROS 接口驱动双臂和夹爪。手臂既支持关节指令，也支持在 `base_link` 坐标系下对模型工具帧做小幅平移或旋转。[天机工程说明](gento02/README.md) · [控制链路与接口](gento02/docs/INTEGRATION.md)

项目记录了双腕各 0.01 rad 的实机往返、双侧夹爪小幅收拢，以及取消和断连停止测试。RGB-D 像素可反投影为相机坐标系中的表面点。要据此引导机械臂抓取，还需确定相机到机器人的安装外参、标定指尖位置，并验证物体跟踪。完整视觉抓放仍待实机验收。[几何与抓放验证记录](gento02/docs/MANIPULATION.md)

2026-10-29 整理的规格书、操作手册、模型与诊断记录可按用途查阅，完整资料包保存在本地工程中。[天机项目资料索引](gento02/reference/tianji-2026-10-29/README.md)

## 智元 G1

G1 后端通过 `a2d_sdk` 和 `cosine_bus` 通信，已接入图像缓存、反馈驱动连续技能、定位/FK/IK/碰撞检查、独立结果检测、RPent 适配和经验评估。2026-10-27 的集成验收在真机上读取了状态和图像。

2026-10-28 按用户决定取消新增的现场标定流程，继续复用 `config/robot.json` 指向的 `assets/g1/head_intrinsic_ours.json`、`assets/g1/head_extrinsic_ours.json`。两文件与 zhailinbo 源工程逐字节一致，本次实验未覆盖参数。摆臂采集、棋盘格求解及其 CLI 入口已从活动代码撤下，代码归档和说明见 [标定流程撤回记录](runs/bread_pick_place_20261028/cancelled_calibration_code/README.md)。常驻执行、连续 Skill、RGB-D 配对和结果检测保留；更换 Agent 框架不要求重新标定。

完整实现、命令、测试和物理测量缺项见 [G1_AGENT_INTEGRATION_20261027.md](docs/G1_AGENT_INTEGRATION_20261027.md)。本地技能可一次运行全部阶段，正常阶段无需模型续发；物理标定、真实轨迹跟踪和抓放成功率仍未完成真机验收。首版 58 项测试记录保留在 [离线框架历史说明](docs/G1_AGENT_OFFLINE_RUNTIME.md)，当前验收以新文档为准。

本目录环境已完成实机只读验证：5 秒收到 948 条有效关节反馈，三路 RGB 均成功保存。完整结果与验证边界见 `docs/VALIDATION.md`。

2026-10-26 的右夹爪测试只发布右末端目标，实际反馈从 `120` 降到约 `44.9`，最终返回 `120`，画面确认闭合。张开和闭合分两次执行，期间的复核超时、预检修正及全部结果保留在验收记录中。这是本地固定动作测试，尚不是 GPT API 自主控制。

### G1 组件与文件位置

| 组件 | 当前文件 | 用途 |
| --- | --- | --- |
| G1 Python SDK 1.5.0 | `vendor/python/a2d_sdk/` | 机器人状态、部件控制和 WBC 接口 |
| 通信运行库 2.0.0 | `vendor/python/cosine_bus/` | DDS 状态/控制消息、相机图像传输；含原生 `.so` |
| 消息定义 0.8.0 | `vendor/python/genie_msgs_pb/` 及同级 `*_msgs_pb`、`*_srvs_pb`、`builtin_interfaces_pb` | 解析 G1 消息、构造命令 |
| Ruckig 0.15.3 | `vendor/python/ruckig.cpython-310-x86_64-linux-gnu.so` | SDK 导入依赖，后续可用于轨迹插值 |
| 机器人描述 | `assets/g1/model.urdf`、`model.srdf` | 关节、连杆、限位、运动学和碰撞几何配置 |
| 相机标定候选 | `assets/g1/head_intrinsic*.json`、`head_extrinsic*.json` | 视觉任务的头部相机内外参，需核对当前硬件 |
| 连接配置 | `config/robot.json` | G1 IP、本机网卡、发现服务、传感器话题 |
| 普通 Python 依赖 | `requirements.txt`、`requirements.lock.txt` | 数值计算、图像解码、protobuf、OpenAI 客户端 |
| Python 解释器和隔离环境 | `.runtime/python/`、`.venv/` | 本地 CPython 3.10.22，不依赖旧 Conda 环境 |
| 模型接入 | `src/gpt_g1/api.py`、`.env.example` | 默认复用本机 Codex 的 API 配置；支持显式环境变量模式 |
| 厂商资料 | `docs/reference/g1_gdk_v1.5.0.pdf`、`g1_product_manual.pdf` | G1 GDK 使用指南与产品手册 |
| 依赖来源和校验值 | `vendor/manifest.json` | 651 个文件的来源、版本、SHA-256 和大小 |

`vendor/python` 是现有实机环境的部署快照，保留 SDK 与通信库原有文件；不是重新下载的厂商安装包。其元数据也一并保留。安装脚本、缓存、历史录像、原策略入口和其他机器人的模型没有导入。

### G1 使用方法

以下命令从本目录运行。无需切换到 `zhailinbo` 账号，也无需启动旧工程。

```bash
# 完整离线模拟抓放，生成计划、事件、时延和候选经验
bash scripts/g1.sh agent-demo

# 常驻模拟工具服务，使用 JSONL 请求与事件
bash scripts/g1.sh agent-serve --data-dir runs/agent_service_mock

# 常驻真实 G1 只读服务；不开放动作执行
bash scripts/g1.sh agent-serve --backend g1-readonly --data-dir runs/agent_service_readonly

# 常驻真实 G1 控制服务；后续工具可发令，连接本身不运动或复位
bash scripts/g1.sh agent-serve --backend g1-control

# 安装/重建本目录的环境；不会连接机器人
bash scripts/bootstrap.sh

# 校验依赖及 SDK 导入；不会连接机器人
bash scripts/g1.sh doctor

# 使用本机已有 GPT API 验证工具调用往返；不连接机器人
bash scripts/g1.sh api-check

# 读取 5 秒双臂关节状态，只创建订阅
bash scripts/g1.sh state --seconds 5

# 读取头部、左腕、右腕 RGB 并保存本地图像，只创建订阅
bash scripts/g1.sh cameras --seconds 5
```

2026-10-26 按用户要求删除独立复位预检模块及 `reset-check` 入口。右夹爪流程已移除整机报警拦截、其他部件静止检查和强制相机复核等待；底盘报警仍写入观测日志，不再阻止右夹爪发令。右夹爪自己的故障、急停信号、反馈有效性和动作结果确认仍保留。固定动作流程见 `docs/DEVELOPMENT.md`；修改后的流程尚未执行实机动作。

现场由用户监督，并有专人值守物理急停。后续不要擅自加入整机报警或场景复核等执行门槛；如需增加，应先说明依据、适用动作和影响。`g1-control` 提供独立手臂、夹爪和 STOP/SERVO 工具；`g1-readonly` 保持只读。原始姿态记录与历史执行结果仍保留。入口、坐标约定和结果含义见 [G1 分步实机控制](docs/G1_DIRECT_CONTROL.md)。

状态和图像写入 `runs/` 下的独立时间戳目录。相机入口保存各路独立采样窗口内的最新帧，不表示三路硬件同步，也不把收到图像当成抓取标定完成。当前工具不会把相机画面发送给云端。

`state` 返回成功要求关节位置和名称布局有效、源时间戳持续变化且未倒退，并正常退出 DDS。它不校验机器人与本机的绝对时钟同步，也不证明运动能力。相机入口的成功表示图像已保存，更新证据和时间信息需查看其 `manifest.json`。

`doctor` 的 `ok` 仅表示本地依赖和导入检查通过。API 配置是否可读取、视觉 mesh 缺失、标定未验证会单独报告。`api-check` 会发起两次小型模型请求，用一个无外部动作的测试函数验证工具往返；不读取或上传机器人图像，不发布运动命令。

首次安装需要网络下载 CPython 和普通 Python 包；厂商库直接使用本地快照。`requirements.lock.txt` 固定普通依赖版本，厂商库版本与文件由 `vendor/manifest.json` 固定。`.tools/bootstrap` 仅用于安装工具，机器人程序使用 `.venv/bin/python`。

### GPT 与 G1 本地执行链路

```text
用户任务
   ↓
GPT / RPent：观察当前状态、选择有限动作或完整技能、处理异常
   ↓
固定工具：观测 / 独立手臂与夹爪动作 / 可选完整抓放技能
   ↓
本地动作检查与执行状态机：坐标和单位、限位、控制权、反馈与超时
   ↓
a2d_sdk + cosine_bus → G1 控制器 → 实际反馈
```

GPT 发起任务级或有限动作调用；高频伺服与轨迹执行留在机器人及本地执行器。真实 G1 后端、结果检测算法和 RPent 工具现已实现，真实动作路径通过替代传输测试；当前设备标定和物理动作尚未验收。接口范围与验证边界见 `docs/G1_AGENT_INTEGRATION_20261027.md`。

工程默认读取本机 `CODEX_HOME`（未设置时为 `~/.codex`）中的 `config.toml` 和 API key 配置。当前配置模型为 `gt-6-as-a`，使用 Responses API；实测服务返回的模型字段为 `gpt-6-astra`，已完成“模型调用测试工具 → 回传结果 → 模型确认”的完整往返。密钥仅在运行时读取，不复制到 workspace 或检测报告。

`api-check` 仅验证模型接入能力，不是自然语言机器人控制入口。业务工具通过 `agent-demo` / `agent-serve` 运行；RPent 通过 `--g1-backend g1-control` 使用分步实机控制。新增控制路径经过离线替代传输测试；这些测试没有执行实机动作或付费模型任务。

也可以显式导出 `OPENAI_API_KEY`、`OPENAI_BASE_URL` 和 `OPENAI_MODEL`，运行 `bash scripts/g1.sh api-check --source env`。`.env.example` 只作模板，CLI 不会自动加载 `.env`；环境变量模式不会混用 Codex 的密钥或模型设置。

官方依据（2026-10-26 查阅）：

- [GPT-6 Astra](https://developers.openai.com/api/docs/models/gpt-6-astra)
- [Function calling](https://developers.openai.com/api/docs/guides/function-calling)

### G1 待验证事项

- **任务与运动验收**：核心代码和离线闭环已实现；真实轨迹跟踪、停止时延、跨客户端控制权及抓放检测准确率仍需单独物理验收。
- **视觉 mesh**：当前 URDF 引用的 23 个 STL/DAE 没有在导入来源中找到。URDF 本身包含 59 处基础碰撞几何，但不能据此宣称整机/场景碰撞检查已就绪。SDK 读状态不依赖这些视觉 mesh。
- **相机与末端参数**：按当前配置复用原工程的 `_ours` 头部相机内外参；其他历史版本仅保留作来源对照。参数复用不代表新增了物理精度验证。当前末端为 OmniPicker，工具变换、夹爪命令量纲与实际抓取位置仍按各自已有证据使用。
- **消息时钟与诊断字段**：先前读取时关节消息日期为 2026-03-12，本机为 2026-10-26；SDK 报告未找到有效 PTP 设备。另有 `neck_error=4294967295` 待解释。持续收到反馈不能代替这些问题的核对。

### 重新导入 G1 依赖

日常运行只使用本目录。仅当需要从指定旧安装重建 vendor 快照时，才运行下面的导入工具；它拒绝覆盖内容不同的本地文件。

```bash
python3 scripts/import_g1_dependencies.py \
  --site-packages /home/zhailinbo/anaconda3/envs/myenv5090/lib/python3.10/site-packages \
  --source-root /home/zhailinbo/ZJAY/RL/robot
```

导入操作不修改源工程。厂商文档和 `docs/reference/G1_NATIVE_SDK.md` 中的旧路径仅作为来源参考。
