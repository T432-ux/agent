# GPT-6 机器人 Agent 控制：智元 G1 与天机 Gento Luna

本项目用 GPT 和 RPent 在智元 G1、天机 Gento Luna v3 680 上执行机器人任务。Agent 根据任务、图像和状态反馈选择工具，两个平台复用本地 Agent 工具接口，各自的后端负责把工具调用转换为机器人命令并返回执行结果。

| 平台 | 运行入口（相对仓库根目录） | 后端 | 使用说明 |
| --- | --- | --- | --- |
| 智元 G1 | [scripts/g1.sh](scripts/g1.sh) | `mock`、`g1-readonly`、`g1-control` | [G1 分步实机控制](docs/G1_DIRECT_CONTROL.md) |
| 天机 Gento Luna v3 680 | [gento02/scripts/rpent.sh](gento02/scripts/rpent.sh) | `gento-readonly`、`gento-control` | [天机接入与启动](gento02/docs/CONTROL.md) |

## Agent-RUA 在 RTX 5090 上的进展

**[打开新版仿真操作台](docs/agent-rua/workbench/README.md)**　Windows 双击 [Start-RUA.cmd](Start-RUA.cmd)。仅看数据可运行 `python -B -S scripts/rua_board/serve.py --open`。启动后进入[本地练习](http://127.0.0.1:18749/#home/Practice)、[第六阶段逐帧回放](http://127.0.0.1:18749/#replay/clarified-held-27b.25)或[榜单对照](http://127.0.0.1:18749/#scores)。视频里的 RoboDojo 双臂任务需连接已配置的 SkyRUA 仿真实例。

[与榜首的可比范围和下一步](docs/agent-rua/workbench/GAP.md) · [独立夹爪下滑实验](docs/agent-rua/workbench/GRIP_PLAN.md) · [界面与仿真复验](docs/agent-rua/workbench/VALIDATION.md)

**第六阶段已在本地仿真验证抓取和横移途中改口。** 同样的布局与中英文要求，落地完成数从 6/16 提高到 14/16。另换新布局和新话，放回 2/2、单件放置 2/2、完成交换 1/2。悬停 1/1 和拒绝 3/3 单列。按新要求评分，不能填入原生榜单。视觉和状态持续更新，改口输入是文字，未验证全双工语音或真机。

[第六阶段结果](docs/agent-rua/stage6/RESULTS.md) · [下载轻量复验包](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/agent-rua-stage6-review.zip) · [分批下载全部视频和图像](docs/agent-rua/stage6/README.md) · [配对明细](docs/agent-rua/stage6/clarified-pairs.csv) · [71 段示例与原始画面](docs/agent-rua/stage6/GALLERY.md) · [离线复验](docs/agent-rua/stage6/REPRODUCE.md)

[下载第五阶段复验包](https://github.com/T432-ux/agent/releases/download/agent-rua-stage5-20261217/agent-rua-stage5-review.zip) · [浏览 28 段录像和 9 张诊断图](docs/agent-rua/MEDIA.md#第五阶段的原始仿真录像) · [完整三视角录像与相机快照](https://github.com/T432-ux/agent/releases/tag/agent-rua-stage5-20261217) · [复验说明](docs/agent-rua/stage5/REPRODUCE.md)

第五阶段首轮已完成。本机仿真中，Agent 根据相机画面规划连续搬放，交换并逐步按键在同任务新布局完成 9/10，另外三项原生任务完成 5/8。变更指令、推理中途改口和已知偏放修复单独计分。见[第五阶段结果](docs/agent-rua/stage5/RESULTS.md)、[逐局数据](docs/agent-rua/stage5/episodes.csv)和[改口记录](docs/agent-rua/stage5/interruptions.csv)。第四阶段的大样本采集已停止。可查[历史实测进度](docs/agent-rua/PROGRESS.md)、[视频与图片](docs/agent-rua/MEDIA.md)、[接手说明](docs/agent-rua/HANDOFF_5090.md)和[早期研发对话](docs/agent-rua/CONVERSATION.md)。

| 任务 | 示例视频 | 研究说明 |
| --- | --- | --- |
| RoboDojo 途中改口 | [半途折返](docs/agent-rua/stage6/media/transit-return-head.mp4) · [交换后按一次](docs/agent-rua/stage6/media/first-swap-end.mp4) · [同色遮挡后中止](docs/agent-rua/stage6/media/first-overlap-wrist.mp4) | [在手改口与反馈](docs/agent-rua/stage6/RESULTS.md) |
| RoboDojo 组合操作 | [腾出空位、交换两块并逐次确认](docs/agent-rua/stage5/media/turns-new-head.mp4) | [已见、新布局与变更指令](docs/agent-rua/stage5/RESULTS.md) |
| LIBERO 自主纠错 | [放错目标后重新观察](docs/agent-rua/unified/inspector/revisit/example/recovery.mp4) | [复核何时有用](docs/agent-rua/unified/inspector/revisit/RESULTS.md) |
| RoboDojo 双臂操作 | [遮挡后的恢复](docs/agent-rua/dojo/example/occlusion.mp4) | [同布局反馈对照](docs/agent-rua/dojo/PAIRED.md) |
| 语音与视觉反馈 | [听到改口时追踪物体](docs/agent-rua/relative/echo/example/order.mp4) | [语音期间的运动顺序](docs/agent-rua/relative/echo/RESULTS.md) |

本次更新包含源码、测试、实验设计、结论和媒体。[第四阶段发布页](https://github.com/T432-ux/agent/releases/tag/agent-rua-5090-media-20261217)提供分组下载的图片与视频，以及可选的[精简运行记录和复核说明](docs/agent-rua/MEDIA.md#精简运行记录)。模型权重与本机运行环境不随仓库分发。

## 天机 Gento Luna v3 680

天机 Agent 可以通过自然语言任务读取机器人状态和相机画面，控制左臂或右臂的七个关节，按基座坐标移动模型工具帧，以及驱动两侧 DM 夹爪。例如，执行“把右手工具帧抬高 3 mm”时，模型只需指定右臂和位移。执行器读取当前七个关节角，求出可行的关节目标，分步发给机器人，再根据关节反馈判断是否到位。项目已在实机上验证这类基础动作，视觉引导的完整物体抓放仍待验收。

### 工程组件与执行链路

| 组件 | 仓库位置 | 职责 |
| --- | --- | --- |
| RPent 入口与共享执行器 | `gento02/rpent_robot/`、`src/gpt_g1/` | 向模型提供天机工具，通过 JSONL 提交任务、查询状态和导出执行记录 |
| 天机后端与机器人侧桥接 | `gento02/gento_agent/`、`gento02/native/` | 读取关节、图像与夹爪反馈，检查动作，向官方 ROS 接口发布目标 |
| 机型与几何模型 | `gento02/config/joint_mapping.json`、`gento02/assets/marvin_description/` | 定义关节顺序、限位和左右工具帧，提供正逆运动学与碰撞检查使用的 URDF 和网格 |
| 设备配置与标定 | `gento02/config/robot_snapshot/`、`gento02/config/calibration/` | 保存实机生效的控制与夹爪配置、GMSL 设备标定和 RealSense 内参 |
| 厂家 SDK 与参考实现 | `gento02/sdk/`、`gento02/reference/` | 保存 Gento SDK 4.7.1、官方消息与驱动资料，供核对版本、接口和单位 |

模型通过 RPent 选择工具，共享执行器将调用交给 `GentoBackend`。工作站经 SSH 转发连接机器人侧桥接，桥接通过官方 ROS 用户输入接口把目标交给原有驱动。关节反馈、控制源、到位结果和停止状态再沿这条链路返回给 Agent。关节轨迹由本地执行器插值，模型无需逐个发送控制周期的指令。[接口与单位约定](gento02/docs/INTEGRATION.md)

### 状态、图像与空间定位

- **关节与工具位姿。** `observe_scene` 返回 22 个实体关节的状态（双臂各 7 个、机身 6 个、头部 2 个），以及控制器状态、控制源和夹爪反馈。`get_arm_pose` 返回指定手臂的七个实测关节角，并用正运动学计算 `left_tool` 或 `right_tool` 在基座 `base_link` 中的位姿。
- **头部与腕部图像。** `get_camera_frame` 分别读取 `head_left`、`head_right`、`wrist_left`、`wrist_right` 四路 GMSL 图像。工具解码 H.264 帧并返回对应的源时间戳，拒绝返回时已超过 2 秒的帧。实机四路均读到 1280 × 720 图像。头部双目的内参、左右目之间的变换和两只腕部相机的内参来自设备 EEPROM。[相机参数与左右目映射](gento02/docs/CAMERA_CALIBRATION.md)
- **RGB-D 与三维点。** `get_rgbd_frame` 按序列号选择 D435 或 D455，用 librealsense 把深度配准到该设备的彩色图。`localize_rgbd_pixel` 再用同次采集的内参和深度，把指定像素反投影为相机光学坐标系内的可见表面点。两台 RealSense 的安装位置和相机到机器人连杆的外参仍待确认，因此目前只能报告相机坐标，不能把这个点直接交给手臂执行抓取。[几何与定位实现](gento02/docs/MANIPULATION.md)

### 双臂与夹爪如何执行动作

| RPent 工具 | 输入 | 执行与结果判定 |
| --- | --- | --- |
| `move_arm_joints` | 选择一侧手臂，给出七个绝对关节角（rad）和时长 | 检查关节限位、步长和速度，用五次插值生成轨迹。结束时核对控制器回显，要求最大实测误差在 0.002 rad 内，并低速稳定至少 0.25 s |
| `plan_arm_pose` | `base_link` 中的目标工具位置与四元数 | 只读求解局部逆运动学，在采样路径上检查模型网格碰撞，返回预览 |
| `move_arm` | 相对当前工具帧的平移（m）和可选旋转增量（rad），均在 `base_link` 中表达 | 用 Pinocchio 求解关节目标，检查模型碰撞并以独立正运动学复核。沿关节空间插值执行，结束时用实测关节角复算工具帧，位置和姿态容差分别为 3 mm、0.01 rad |
| `set_gripper` | 一侧夹爪的归一化目标 `u` 和完成条件 | 当前驱动映射为电机目标 `1.6 × (1 − u)` rad。默认 `settled` 检查反馈是否稳定，显式 `target` 还要求电机角误差在 0.05 rad 内。`assess_gripper_state` 可复查位置、速度与扭矩 |

单次关节动作每关节最多变化 0.05 rad，单序列相对起点最多偏移 0.15 rad。工具帧单次平移上限为 3 cm，旋转增量范数上限为 0.15 rad；还须在当前姿态下求出满足关节约束的解。执行时机器人侧只接受一个活动任务，其余关节组保持接管时的目标。手臂任务取消或约 1 秒未收到心跳时，桥接停止推进轨迹、保持最后目标并释放控制源。执行记录中的 `stop_confirmed` 表示是否取得停稳反馈。[动作约束与停止行为](gento02/docs/CONTROL.md)

### 从只读观测到实机控制

以下命令从 Linux 工作站的仓库根目录开始。共享执行器使用根目录的 `.venv`，RPent 使用 `.venv-rpent`。读取 GMSL 图像还需要工作站上的 `ffmpeg` 和 `ffprobe`。从主分支检出代码时，需要让 RPent 的 `robots.gento` 指向本项目的适配包。已有完整工作区可直接使用原链接与环境。[工作区恢复说明](WORKSPACE-UPLOAD.md)

```bash
# 从主分支检出时，补上 RPent 的机型入口
test -e integrations/RPent/robots/gento || \
  ln -s ../../../gento02/rpent_robot integrations/RPent/robots/gento

cd gento02
bash scripts/connect.sh tunnel
```

首次部署或机器人重启后，在隧道建立后依次运行下面三条命令。它们部署本项目的桥接程序、启动控制桥接和只读图像订阅器。已运行这些服务的设备可直接进入状态检查。电机使能、清除故障和回零均由现场操作独立完成。

```bash
bash scripts/connect.sh stage
bash scripts/connect.sh start
bash scripts/connect.sh vision-start
```

```bash
# 检查实际关节反馈、命令计数和 motion_ready
bash scripts/connect.sh status

# 只读 Agent 任务。使用当前进程已配置的 OPENAI_API_KEY 和 OPENAI_BASE_URL，
# 并将 --model 设为该服务提供的模型。下面是项目验收时使用的模型名。
bash scripts/rpent.sh --planner api --model openai:gt-6-as-a --gento-backend gento-readonly \
  --gento-instruction '读取左臂关节角和 head_left 图像，报告观测，以 agent_observation 结束。'
```

需要模型执行动作时使用 `--gento-backend gento-control`。例如，原位保持任务先由 `get_arm_pose` 获取左臂当前七个关节角，再由 `move_arm_joints` 原样下发并检查实测结果。接管手臂前要求两臂均处于关节阻抗模式、反馈有效且静止。以下命令可复核同一条工具链，第二条会向真机发送保持指令。两项检查均无需调用模型服务。

```bash
../.venv-rpent/bin/python -B scripts/check_rpent_link.py
../.venv-rpent/bin/python -B scripts/check_rpent_link.py --execute-hold
```

程序也可通过 `bash scripts/agent_serve.sh` 启动默认只读的 JSONL 服务。例如，在服务的标准输入写入一行 `{"id":"pose-1","tool":"get_arm_pose","arguments":{"side":"left"}}` 即可查询左臂。控制模式通过 `GENTO_BACKEND=gento-control` 选择，动作按 `prepare_skill`、`start_skill`、`get_task_status` 的顺序提交和跟踪。RPent 默认把运行记录写入 `gento02/runs/rpent/`，JSONL 服务写入 `gento02/runs/agent/`。

### 实机验证结果与待完成事项

以下为项目 2026-11-12 在 Gento Luna v3 680 上的验收记录。工具帧误差均由实测关节角和 URDF 正运动学算得，指尖在物理空间中的精度还需外部测量。[实机测试记录](gento02/docs/CONTROL.md)

| 实机测试 | 记录结果 |
| --- | --- |
| 左右腕关节往返 | 两侧分别增加 0.01 rad 后返回，最大返回误差左侧约 0.00119 rad、右侧约 0.00171 rad。主动取消、心跳中断停止和 RPent 原位保持均通过 |
| 工具帧位姿增量 | 右臂上移 3 mm 后返回，模型工具帧返回位置误差约 0.96 mm。左臂腕部旋转后执行反向增量，返回误差约 1.10 mm、0.00207 rad。另一次左臂近伸直姿态下的竖直 3 mm 目标逆解未收敛，执行器拒绝发令 |
| 真实模型驱动夹爪 | 左夹爪依次执行归一化目标 0.95（稳定反馈）和 1.0（严格到位），实测电机角分别约 0.0467 rad、0.0410 rad，均满足各自完成条件。另一次连续闭爪试跑在第 13 段超时，误差约 0.0643 rad，超过 0.05 rad 容差，保留失败结果 |

**完整抓放仍待实机验收。** 从“读到物体表面点”走到“抓起并放稳”，还缺经过验证的相机安装外参、指尖工具中心点（TCP）、夹爪开度与接触标定，以及对物体的持续跟踪。现有碰撞预览覆盖机器人模型中的网格，手指与周围物体仍需建模。要确认一次抓放成功，还要观测物体随夹爪移动，并在释放后稳定留在目标区域。[抓放验证范围](gento02/docs/MANIPULATION.md)

2026-10-29 的本地资料快照包含 Luna 规格书、上位机与遥操作手册、头部相机外参计算资料、动力学模型、位置阻抗与离线正运动学检查。持有资料包时可打开解压目录的 `天机/index.html` 离线浏览。[天机项目资料索引](gento02/reference/tianji-2026-10-29/README.md)

## 智元 G1

G1 后端通过 `a2d_sdk` 和 `cosine_bus` 通信，已接入图像缓存、反馈驱动连续技能、定位/FK/IK/碰撞检查、独立结果检测、RPent 适配和经验评估。2026-10-27 的集成验收在真机上读取了状态和图像。

### Agent-RUA 组合操作与离线评估

Agent 现在可以按可抓物和容器角色复用抓放技能，用 `get_rgbd_view`、`find_object`、`measure_rgbd`、`refine_object` 查询同帧三维信息，用 `agent-evaluate-runs` 比较决策延迟、工具开销和执行结果。见 [Fast-RUA 对照、调用示例和离线验收](docs/FAST_RUA.md)。

第二阶段在合成 RGB-D 桌面上接入了本地视觉语言模型。用 `look` 选择当前画面中的角色，`place_object` 支持放入、放在左侧或右侧，连续任务会逐步检查物体、方向和其他物体是否被移动。见 [中文任务示例](docs/FAST_RUA.md#模拟桌面上的多步任务) 和 [实测结果、误选与失败恢复](runs/g1_visual_agent_20261213/RESULTS.md)。这些成绩只覆盖模拟执行。

要测试没有单独写过脚本的路径，可以用 [组合动作示例](docs/FAST_RUA.md#组合相对运动和搬放)。`stepwise` 让模型自行判断任务做了几步，`compose` 还允许它用一次 `act` 请求组合平移、抬升、对齐和返回。执行器逐段核对物体位置。这个扩展仅用于模拟，原生 G1 沿用原执行路径。[原版同机对照与当前边界](runs/g1_baseline_20261214/RESULTS.md)区分了完成动作、符合指令和主动停下。

本机离线报告可以查看 [46 条组合回归](runs/g1_baseline_20261214/latest.html)和 [8 条三物体深度首测](runs/g1_baseline_20261214/triple.html)。后者固定彩色图和标注，轮换各物体深度，并检验最高或最低处并列时能否按要求停下。两组都是自建模拟场景。

在 Linux 项目根目录运行 `PYTHONPATH=src python -m gpt_g1 agent-demo --mock-scene docs/examples/generic_scene.json` 可验证换物体后的模拟抓放。默认模拟场景保存在 [config/mock_scene.json](config/mock_scene.json)。视觉候选仅供观察，真机任务仍需显式注册的对象、目标和执行条件。

### G1 集成记录

2026-10-28 按用户决定取消新增的现场标定流程，继续复用 `config/robot.json` 指向的 `assets/g1/head_intrinsic_ours.json`、`assets/g1/head_extrinsic_ours.json`。两文件与 zhailinbo 源工程逐字节一致，本次实验未覆盖参数。摆臂采集、棋盘格求解及其 CLI 入口已从活动代码撤下。原标定撤回记录位于 `runs/bread_pick_place_20261028/cancelled_calibration_code/README.md`，本地副本未包含该历史记录。常驻执行、连续 Skill、RGB-D 配对和结果检测保留。更换 Agent 框架不要求重新标定。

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
