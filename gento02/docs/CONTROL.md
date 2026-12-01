# Gento 控制链路

双臂关节控制、有限夹爪动作和相机工具已实机验证。基础动作现在同时支持模型工具帧位姿增量，不需要相机安装外参或实测指尖 TCP。链路为 RPent 工具 → workspace 共享 `ServiceClient`/`AgentRuntime` → Gento 后端 → SSH 本地转发 → 机器人桥接 → 官方 ROS user 输入 → 原有驱动。桥接复用机器人安装的 ROS 消息和服务，不建立第二条 SDK 控制连接。

Gento 的实现均在 `gento02`。`workspace/integrations/RPent/robots/gento` 是到 `gento02/rpent_robot` 的相对软链接。现有 G1 公共执行器增加了可选技能引擎和 backend 注册入口，G1 资源没有复制过来。

新增 `geometry_status`、`localize_rgbd_pixel`、`plan_arm_pose`、`assess_gripper_state` 四个只读工具，已通过实际 RPent 入口验证。`plan_arm_pose` 返回只读逆解与碰撞预览；新增 `move_arm` 将当前位姿增量编译为受限关节动作。三维点仍在相机光学坐标系。覆盖范围、物理缺项及最近闭爪复核见 [MANIPULATION.md](MANIPULATION.md)。

## 启动

沿用 workspace 的 `.venv` 和 `.venv-rpent`。机器人官方服务需正常运行；执行关节动作要求双臂均在关节阻抗状态 `2`，头部/机身为 `1` 或 `2`，反馈新鲜且静止。连接和启动脚本不自动清故障、使能电机或回零。

已部署的机器人只需连通后台 SSH 转发并读状态：

```bash
cd /home/lzf/workspace/gento02
bash scripts/connect.sh tunnel
bash scripts/connect.sh status
```

使用已核实的 `config/ssh_known_hosts`。首次 SSH 登录会正常提示密码；密码不写入文件。控制与相机转发分别监听 `127.0.0.1:18765`、`127.0.0.1:18766`，后台连接记录在 `.runtime/ssh-control`。`status` 实际贯通共享 agent 到 ROS 读取 22 个关节，并确认本次检查没有增加命令计数，报告写入 `runs/`。

首次部署或官方容器重建、机器人重启后，在上述 tunnel 成功后运行：

```bash
bash scripts/connect.sh stage
bash scripts/connect.sh start
bash scripts/connect.sh vision-start
bash scripts/connect.sh status
```

`stage` 只传输项目代码、关节映射和专用令牌。`vision-start` 在 Jazzy 宿主机启动本项目只读相机订阅器，复用运行中的官方 H.264 话题；`vision-stop` 仅停止该订阅器。`start` 通过 SSH 终端调用 sudo，在现有 `apex-robot` 容器内编译并启动项目桥接。已有桥接运行时拒绝重复启动。项目源码临时放在容器 `/dev/shm/gento02-agent`；该挂载禁止执行 ELF，编译后的发布器位于可执行的 `/var/log/apex/gento02-agent/gento_ros_writer`。官方服务无需重启，候选配置无需应用。

部署更新可在没有活动任务时依次执行 `stop`、`stage`、`start`。`stop` 仅终止本项目桥接，先取消其活动任务；`disconnect` 关闭本项目 SSH 通道。通道没有自动重放动作功能，桥接重启后必须重新开启 agent 会话。

断网恢复后，先重新运行 `tunnel` 和 `status`。`status` 分别报告观察链路与 `motion_ready`；ROS 消息仍在刷新时，官方 SDK 也可能已经断线。此次断网后的实际表现是控制组全为 `-1`、故障查询返回 `-27`（官方 SDK 的 `FUNC_RET_LINK_LOST`），而容器健康检查仍显示正常。

2026-11-12 的恢复使用原生效第 7 版配置重启现有 `apex-robot` 容器，重新启动项目桥接，再通过官方 `ready` 恢复反馈、通过 mode 3 的当前位姿初始化恢复关节阻抗模式。期间没有回零或应用候选配置。原位保持和客户端失联停止重新验证通过，见 [网络恢复验收](../observations/recovery_20261112/acceptance.json)。连接脚本不会自动执行这些使能/模式操作；新的桥接 boot ID 会使旧会话失效，不能重放断线前的任务。

## Agent 入口

沿用现有模型服务的凭据与地址，先做观察。API planner 必须显式指定 `--model`；下例使用本机已有的 `openai:gt-6-as-a`，`OPENAI_API_KEY` 和 `OPENAI_BASE_URL` 需在启动进程环境中提供，脚本本身不读取 Codex 配置或复制凭据：

```bash
bash scripts/rpent.sh --planner api --model openai:gt-6-as-a --gento-backend gento-readonly \
  --gento-instruction '读取双臂关节和控制器状态，然后报告结果。'
```

动作入口使用 `gento-control`。以下任务仅发一次原位保持目标：

```bash
bash scripts/rpent.sh --planner api --model openai:gt-6-as-a --gento-backend gento-control \
  --gento-instruction '用 get_arm_pose 读取左臂七个当前关节角，原样传给 move_arm_joints，duration_s=1.0；检查结果后以 joint_executor 结束。'
```

`scripts/rpent.sh` 固定 `--robot gento`，其余 planner/model 参数与原来的 RPent 启动方式一致。图像解码使用工作站已安装的 `ffmpeg`/`ffprobe`，RGB-D 使用 `.venv` 中的 NumPy/OpenCV；RPent 图像记录使用其环境中的 imageio。支持 CLI 与 Toolkit；Dashboard、VLA、探索流程未接入。未指定输出目录时数据位于 `gento02/runs/rpent`，多轮实验可用 `--output-dir` 指定不同目录。

不调用外部模型的确定性入口验收：

```bash
../.venv-rpent/bin/python -B scripts/check_rpent_link.py
../.venv-rpent/bin/python -B scripts/check_rpent_link.py --execute-hold
```

第二条命令会实际执行一次原位保持。其检查包括真实工具调用、测量结果、`finish`、记录落盘和拥有的进程退出。这两条确定性检查不调用外部 LLM。另有一次真实模型驱动的左夹爪闭合试跑，模型到执行器的调用成立，但闭合任务未通过，见文末记录。

原有 JSONL 协议也可直接使用：

```bash
GENTO_BACKEND=gento-control bash scripts/agent_serve.sh
```

启动后等待请求，例如：

```json
{"id":"state-1","tool":"observe_scene","arguments":{}}
{"id":"pose-1","tool":"get_arm_pose","arguments":{"side":"left"}}
```

JSONL 使用 `prepare_skill` → `start_skill` → `get_task_status`/事件流，关节技能为 `gento.joint_sequence.v1`，夹爪技能为 `gento.gripper_sequence.v1`，工具位姿增量技能为 `gento.cartesian_sequence.v1`。一次序列只包含一种执行器类型。`cancel_task` 取消活动任务，`export_episode` 导出终态。Gento episode 标为 `gento-actuator-episode-v1`；共享协议保留原有 `g1-agent-v1` 版本标签，其名称不代表机器人型号。

## 工具与控制约束

| RPent 工具 | 当前行为 |
| --- | --- |
| `observe_scene` | 22 个关节、官方控制状态、控制源及原始夹爪反馈；不包含图像 |
| `get_arm_pose` | 当前七个关节角及 URDF `left_tool` / `right_tool` 在 `base_link` 下的 FK；指尖 TCP 未实测 |
| `move_arm_joints` | 一只手臂七个绝对目标角，单位 rad；等待实测到位和释放控制源 |
| `move_arm` | `base_link` 下当前工具帧的平移/旋转增量，编译后沿关节插值执行并核对模型工具帧到位 |
| `set_gripper` | 默认返回新鲜稳定反馈；`completion="target"` 额外要求电机到位，不代表接触或夹持 |
| `get_camera_frame` | `head_left`、`head_right`、`wrist_left`、`wrist_right` 四路新鲜图像、原始时间戳及记录 |
| `get_rgbd_frame` | 按 `serial` 读取 D435/D455 的彩色图和配准深度，安装位置未指定 |
| `finish` | `joint_executor`、`gripper_executor` 或 `agent_observation` 分别记录对应证据；不升级成物体任务成功 |

每步关节增量上限 `0.05 rad`，单序列相对起点总偏移上限 `0.15 rad`；速度上限 `0.04 rad/s`，加速度上限 `0.08 rad/s²`，采用五次插值。每步时间范围 `0.5–15 s`，仍必须满足速度/加速度要求。关节限位取自官方 URDF。

到位要求新鲜关节反馈、最大关节误差 `0.002 rad`、低速稳定至少 `0.25 s`，且官方控制器命令回显与目标一致。其他手臂、机身、头部保持接管时的目标；动作期检测头部/机身偏移。正常结束或取消先保持最后发送目标，再将官方控制源设为 `idle=0`；不关闭电机动力。

机器人侧只接受一个活动任务。会话与桥接 boot ID 绑定，同请求 ID 幂等，网络结果不确定时不自动重新执行。工作站每约 `0.1 s` 更新任务心跳，机器人侧 `1 s` 无心跳时停止推进轨迹并执行保持/释放；普通状态读取不续期。反馈缺失或停止不能确认时明确记录 `stop_confirmed=false`。这项看门狗针对已测试的客户端失联路径，不替代实体急停。

## 工具位姿增量

`move_arm(side, delta_xyz_m, delta_rpy_rad=None, duration_s=3)` 控制官方 URDF 的 `left_tool/right_tool`。平移单位米，旋转为基座坐标下的外禀 XYZ 欧拉增量（rad），左乘当前旋转。每次只准备一个当前位姿目标，平移范数最多 0.03 m、旋转参数范数最多 0.15 rad；逆解仍限定每关节最多 0.05 rad，并继续检查原有关节速度、加速度和限位。因此范围内的笛卡尔输入也可能因当前姿态无法求解而被拒绝。

使用机器人安装的 Pinocchio 和官方 URDF 求解，并检查采样路径上的模型网格；本地独立 FK 再核对返回解。起始反馈变化或桥接重启会拒绝旧计划。动作复用原有单拥有者关节执行器，结束后按反馈重新计算工具帧，核对 3 mm / 0.01 rad 容差。轨迹为关节插值，不承诺工具空间直线。相机/TCP 标定不参与这类基本动作的准入；手指和环境不在现有模型碰撞检查范围内。

## 夹爪

使用现有官方 `/tj/control/gripperValueL`、`gripperValueR`（`std_msgs/Float32`），由原 DM 驱动执行。当前双侧反向映射为 `motor_target_rad = 1.6 * (1 - target_normalized)`；`1` 对应零电机目标，降低归一化值使空夹爪小幅收拢。每步目标相对测得位置/前一步目标变化不超过 `0.15 rad`，速度不超过 `0.12 rad/s`，加速度不超过 `0.3 rad/s²`。

五项官方反馈依次是电机位置、速度、扭矩、MOS 温度和电机温度。`_err` 话题承载 DM 状态字：`0` 为未使能，`1` 为正常使能，不能把零当成运行正常。动作前核对新鲜反馈、当前官方映射/增益、空闲手臂和其他发布者；发现竞争指令时停止本项目后续发布。启动时不自动启用夹爪，未使能时需现场按官方界面流程恢复；此次验收只调用了一次官方 reset/enable，并保留记录。

RPent `set_gripper` 默认 `completion="settled"`，与已有 G1 基础工具一致：结束发令后，至少 3 个不同回调的反馈跨越 0.3 s，位置波动不超过 0.005 rad、速度不超过 0.03 rad/s，才认证稳定响应。显式 `completion="target"` 还要求电机误差不超过 0.05 rad。旧 JSONL 夹爪步骤省略该字段时继续使用严格的 `target` 模式。停止或断连保留最后官方目标，独立检查新鲜稳定反馈，不再要求达到原目标才能确认停稳。官方反馈无源消息头，序号是桥接接收回调计数，不宣称是传感器源时间戳。实测返回零目标仍有约 `0.03–0.04 rad` 偏差，开度的毫米值、回差、接触和抓取成功尚未标定。

RPent 动作响应直接包含 `stop`、`actuator_evidence`、`gripper_response_verified` 和 `gripper_goal_verified`。默认模式只认证稳定响应，即使没有实际移动也会如实报告 `response_changed=false`；显式 target 模式通过才认证目标到位。证据分别保存目标、实际电机误差、是否发生位移、是否在容差内；两种模式均不认证接触。每段开始都用当时实测位置复查限幅，前一段未到位时不会沿旧目标继续扩大步长。完整记录仍保存到 episode。官方映射中的 `1.6 rad` 是配置的电机目标上限，不能当成这副爪指已经标定的物理闭合终点。

## 相机与 RGB-D

四路图像工具默认开启，可用 RPent `--gento-no-cameras` 或共享服务 `--no-cameras` 关闭。相机读取器只保存有界的当前 H.264 GOP；断帧或时间戳倒退后等待新关键帧。工作站按视频包偏移绑定实际解码帧的源时间戳，拒绝返回年龄超过 `2 s` 的 GMSL 帧。RPent 同时保存 PNG、源数据和元数据；当前工具图像保留光学畸变。

```json
{"id":"image-1","tool":"get_camera_frame","arguments":{"camera":"head_left"}}
{"id":"depth-1","tool":"get_rgbd_frame","arguments":{"camera":"261922074849"}}
```

共享 JSONL 的 RGB-D 参数名为 `camera`，值是设备序列号；RPent 工具使用 `serial`。D435 为 `261922074849`，D455 为 `262622300609`。有限采集程序在宿主机通过已安装的官方 librealsense SDK 打开指定 USB 设备，读取后停止 pipeline；不重启官方相机服务，不抢占已有设备使用者。RGB-D 采集要求当前没有活动动作任务。

保存原始 RGB、Z16 深度、官方 `rs2::align` 配准到本设备彩色图的深度、以米为单位的 `.npy`（无效值为 NaN）、预览以及实际帧的内参/时间戳/设备内部变换。检查源时间戳域一致、帧对差不超过 `40 ms`，返回时年龄的保守上界不超过 `8 s`。深度比例来自官方 SDK；每次使用实际流内参，不用历史导出的示例 profile 替代。设备内部配准不等于相机到机器人的安装外参，也不构成外部量尺验证。

独立采集与完整视觉入口验证：

```bash
../.venv/bin/python -B scripts/capture_realsense.py --serial 261922074849 --output runs/rgbd_example
../.venv-rpent/bin/python -B scripts/check_vision_link.py --output runs/vision_check
```

输出目录必须不存在。两台 RealSense 尚未与 Gento 头/腕安装坐标对应，不能将深度直接转换成机器人运动目标。

## 官方接口中的已验证细节

- 官方 `/tj/control/set_input` 要求两臂均为状态 `2` 才接受非 idle 输入；HTTP 的 `control_ready=true` 本身不足以说明能接管。
- 实机曾返回 `success=false,error_code=0`，而 HTTP 兼容层错误地显示成功。当前 C++ 调用严格要求服务 `success=true`，并核对 `/tj/control/input_mode` 的实际反馈。
- user 输入必须包含左臂 7、右臂 7、机身 6、头部 3 个位置；头部只有两个实体关节，第三槽固定补零。仅发布手臂会被官方复用器挡住。
- ROS user 位置使用 radians；直接 SDK 手臂接口使用 degrees，不混用。
- `MoveJ.srv` 文件存在，但实机没有注册 MoveJ 服务，当前链路不调用它。
- `docker exec` 不会继承官方 entrypoint 环境，且容器中 `/etc/apex/module-runtime.env` 是失效链接。桥接从运行中的官方驱动导入白名单 DDS 环境：CycloneDDS、domain 24、网卡 `mgbe0_0`，不读取或输出其他环境字段。

## 验收范围和剩余工作

2026-11-12 的原始记录及源码哈希见 [acceptance.json](../observations/control_20261112/acceptance.json)。左右腕分别完成 `+0.01 rad` 后返回，最大返回误差分别约 `0.00119`、`0.00171 rad`；主动取消、心跳中断停止及 RPent 原位保持均通过。早期失败记录也保留，最终验收明确引用成功记录。

本轮扩展记录见 [extension acceptance](../observations/extension_20261112/acceptance.json)：四路 GMSL 图像和两台 RealSense RGB-D 通过真实 RPent 工具、记录落盘及进程清理；双侧夹爪完成小幅电机目标动作。更新后的命令通道另复测了原位关节保持、取消和断连停止。仍缺相机光学坐标到机器人安装 link 的外参、外部量尺验证、夹爪开度/接触标定和完整环境碰撞规划。工具帧位姿增量的新增验收见下文；尚未完成自主物体抓放验收，不将执行器到位标为抓放成功。

2026-11-12 的[真实 Agent 左夹爪试跑](../observations/live_agent_gripper_20261112/report.json)使用现有模型服务 `openai:gt-6-as-a` 和 RPent API planner。第一次因任务提示误引用未直接返回的停止字段，在一段成功动作后结束；修正提示后从实测位置继续，完成 12 段，第 13 段到位超时。最后目标约 `1.16582 rad`，实测约 `1.10151 rad`，误差约 `0.06431 rad`；该动作的 `stop_confirmed=false` 保留原样。随后只读观测显示低速且无活动任务，图像显示指尖接近贴合，但尚未验证实际闭合/接触终点。最终归一化零目标未发送，任务结果为失败；没有调整限幅、增益或继续加大目标。[前后图像](../observations/live_agent_gripper_20261112/before_after.jpg)和完整模型调用均已保存。

## 2026-11-12 基础动作扩展验收

基础动作已按现有 G1 链路的使用方式贯通；相机安装外参、指尖 TCP 和物体成功检测不作为关节、工具帧增量、夹爪动作的前提。新增记录统一见 [基础控制验收](../observations/basic_control_20261112/acceptance.json)。

- 右臂 `move_arm` 上移目标 3 mm 后返回，两步均通过关节回显、实测到位及停稳；工具帧返回位置误差约 0.96 mm。
- 左臂以约 0.01 rad 腕部旋转生成工具帧增量，再执行等量反向增量，两步通过；工具帧返回误差约 1.10 mm / 0.00207 rad。
- 真实 RPent API planner 的 `openai:gt-6-as-a` 完成左夹爪 `0.95` 默认 settled 和 `1.0` 显式 target 两步任务。第一步实测 0.046730 rad（目标 0.08），第二步实测 0.041008 rad（目标 0），均确认新鲜稳定反馈和停稳，且位置确有变化。第二步在本适配器的 0.05 rad 到位容差内；这不是精确恢复起始开度。完整模型调用、图像和 episode 见 [真实 Agent 记录](../observations/basic_control_20261112/live_gripper_agent/report.json)。

失败记录同样保留：左臂当前近伸直姿态的纯竖直 3 mm 目标未收敛，零命令拒绝；第一次左臂旋转成功后，按实测残差精确回到原工具位姿的逆解用了较大关节调整，返回动作超出原有 0.002 rad 关节误差门限。随后关节回原位检查也未通过，原 `goal_timeout` 和 `stop_confirmed=false` 均未改写。后续相对增量往返通过，不证明所有姿态下的精确回原位能力；没有放宽关节到位或运动限幅。

上述工具帧误差来自 URDF 加实测关节的 FK，不是外部量尺测得的指尖精度。夹爪 0.05 rad 是项目验收容差；原模型转述中把它称为“官方容差”并不准确，原始 transcript 保留并在验收备注中纠正。旧的全闭合失败不受本次小幅动作成功影响。

重跑有界工具帧试验（会实际运动，需按当前姿态选取动作）：

```bash
../.venv-rpent/bin/python -B scripts/run_tool_pose_trial.py --side right --execute \
  --output observations/new_right_tool_trial
../.venv-rpent/bin/python -B scripts/run_tool_pose_trial.py --side left --mode wrist \
  --return-mode inverse-offset --execute --output observations/new_left_offset_trial
```

`measured-goal` 返回模式重新求解初始工具位姿；`inverse-offset` 执行等量反向位姿增量，之后仍检查相对于该次起点的 3 mm / 0.01 rad 返回误差。两者返回到位要求都保留；它们不是同一个求解目标。
