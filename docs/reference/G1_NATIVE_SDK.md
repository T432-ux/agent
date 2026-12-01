# G1 原生 SDK：机器人如何运动

日期：2026-09-11。当前学习主线。本文不依赖 `workspace_zzh`、RobotEnv、pi0.5、RTC 或任何策略服务。

## 1. 学习对象与源码边界

需要掌握的是：**连接和读状态 → 选控制部件 → 构造目标 → 下发 → 读反馈 → 判断到位或停止**。

核心入口：`from a2d_sdk.robot import RobotDds, RobotController`。本轮仅阅读代码，没有执行这条导入或创建实例。

本机静态检查的安装版本为 `a2d_sdk 1.5.0`；同级 SDK 目录的 version 文件还包含 `1.5.1.0e0fa47e` / `v1.5.0`，不能假定组件完全一致。

源码位置：

- SDK 公共 API：`/home/zhailinbo/anaconda3/envs/myenv5090/lib/python3.10/site-packages/a2d_sdk/robot.py:94`。
- 原生运控消息实现：`/home/zhailinbo/anaconda3/envs/myenv5090/lib/python3.10/site-packages/a2d_sdk/core/motion_control/motion_control.py:31`。
- 部件标识/控制类型：`/home/zhailinbo/anaconda3/envs/myenv5090/lib/python3.10/site-packages/a2d_sdk/core/motion_control/motion_control_config.py:57`。
- 原生部件示例：`python_example/example/robot_control/robot_control.py:97`、`python_example/example/robot_test/robot_test.py:48`。
- 轨迹示例：`python_example/example/motion_control/trajectory_tracking_control/ABS_JOINT.py:6`、`python_example/example/motion_control/trajectory_tracking_control/DELTA_POSE.py:37`。
- 厂商说明：本地 `智元精灵G01 GDK v1.5.0版使用指南-0710.pdf` 第 2、5、7、8 章。

下文短写的 SDK `robot.py`、`motion_control.py` 均指上述安装位置。

Python SDK 负责服务请求、消息构造和发布；机械臂驱动、实时伺服、实际 IK/动力学和控制权仲裁在机器人侧。不能把“读懂 Python SDK”说成已审计完固件，也不能把消息发布成功说成电机已执行成功。

## 2. 两条控制路径

```text
路径 A：RobotDds.move_* → 关节/部件命令或 BodyPose 服务 → 机器人
路径 B：RobotController → WBC 运控消息 → 机器人侧运控 → 机器人
```

原生示例把路径 A 与接入 motion_control 的路径区分开。即使 topic 名有 `/wbc/`，也不能把 `move_arm` 等同于运控轨迹规划接口。

### 路径 A：直接控制部件

| 目标 | 原生接口 | 调用端输入 | 特性 |
| --- | --- | --- | --- |
| 双臂关节 | `RobotDds.move_arm(positions)` | 左 7 + 右 7，共 14 个 rad | 发绝对关节位置；没有 duration/speed 参数，不自动生成过渡轨迹 |
| 双夹爪 | `move_gripper(positions)` | `[left, right]`，SDK 支持归一化或历史原始范围 | 左右分 topic 发布；不与手臂绑在一个动作向量里 |
| 灵巧手 | `move_hand(positions)` | 左 6 + 右 6，rad | 与二指夹爪不同，必须核对安装的末端类型 |
| 灵巧手简化控制 | `move_hand_as_gripper(positions)` | 两个 `0..1` 值 | SDK 映射为每只手的 6 个关节角 |
| 头部 | `move_head([yaw, pitch])` | rad、rad | SDK 转 degree，经 `/wbc/body_pose` 发出 |
| 腰部 | `move_waist([pitch, lift])` | rad、**cm** | pitch 转 degree，lift 保持 cm |
| 头腰一起 | `move_head_and_waist(head, waist)` | head 为 rad；waist 为 rad/cm | 一个 BodyPose 请求，joint_flag=15 |
| 底盘 | `move_wheel(linear, angular)` | 前向线速度 m/s、绕 z 角速度 rad/s | 不是移动距离；SDK 不自带计时循环或结束时自动发零速度 |

手臂消息为 `sensor_msgs` 风格 JointState：设置固定的 14 个名称和 position，发 `/wbc/arm_command`。SDK 不替调用者补齐另一只手臂，也不验证速度、加速度或整条路径。只给 7 个角度不是合法的“双臂 14D 的简写”。

部件控制也不要求先创建相机对象或加载模型。需要 FK 时才另外读 URDF；需要相机系目标时才另外做标定转换。

实现依据：SDK `robot.py` 的 `move_wheel` 第 577 行、`move_hand` 第 637 行、头腰第 648 行、夹爪第 710 行、手臂第 725 行。

### 路径 B：运控原生接口

| 目的 | 接口 | 与其他接口的关键区别 |
| --- | --- | --- |
| 指定部件的单点绝对关节目标 | `set_joint_position_control(lifetime, joint_group)` | 字典指定控制组，可只包含左臂或右臂 |
| 指定手臂的单点绝对末端目标 | `set_end_effector_pose_control(lifetime, control_group, left_pose, right_pose)` | xyz + 四元数，不是 xyzrpy |
| 一串关节/末端目标 | `trajectory_tracking_control(infer_timestamp, robot_states, robot_actions, robot_link, trajectory_reference_time)` | 每点可选择 ABS_JOINT、ABS_POSE 等类型 |
| 读取运控状态 | `get_motion_status()` | 返回模式、错误、末端位姿、碰撞对和时间戳 |
| 请求运动模式 | `set_motion_control_mode(mode)` | 0 STOP、1 SERVO、2 PLANNING；不是查询接口 |
| 请求软件停止 | `set_motion_stop()` | 发布 MotionStop，之后仍要确认状态和实际反馈 |

这些原生控制方法本身不会统一执行“读取状态、切 Servo、检查碰撞、发布、确认到位”的完整流程。必要的调用前检查和反馈判断仍需由直接控制程序负责。

## 3. 如何指定某个关节/部件运动

### 3.1 双臂直接关节命令

`move_arm` 顺序固定为：

```text
[Lq1, Lq2, Lq3, Lq4, Lq5, Lq6, Lq7,
 Rq1, Rq2, Rq3, Rq4, Rq5, Rq6, Rq7]
```

它控制的是**目标角度**，不是“从当前角度再加这么多”。如果想只改变左侧一个关节，必须基于新的双臂反馈构造完整目标，其余元素保持对应当前值，再规划受限的过渡点。

平滑运动的实际做法是：读取 q14 → 生成一系列小步关节目标 → 按控制节拍逐点 `move_arm` → 继续读反馈。SDK 示例和原生 `reset` 使用 Ruckig，间隔 0.01 s。这个示例节拍不是说任意姿态都可以安全地按 100 Hz 执行。

### 3.2 单点关节运控：只选择一个部件

`RobotController.set_joint_position_control` 使用 `joint_group` 字典和位掩码，不要求拼成 joint16：

| 字典 key | Python 值类型 | 控制位 |
| --- | --- | --- |
| `head_yaw` / `head_pitch` | 标量 float | 1 / 2 |
| `left_arm` / `right_arm` | 各 7 个关节值的序列 | 4 / 8 |
| `waist_lift` / `waist_pitch` | 标量 float | 16 / 32 |
| `left_tool` / `right_tool` | 末端关节值序列 | 128 / 256 |

例如字典只包含 `left_arm`，SDK 只设置左臂控制位，不必为了动左臂而附带发送夹爪。

**注意源码与示例的差异：** SDK docstring/手册 Python 字典把头腰写成 `[0.0]`，但生成消息字段是标量 double，且函数直接赋值；这里实际应是标量，不是单元素列表。双臂及 tool 字段才是 repeated double。本轮从序列化 protobuf 描述符静态确认了这一点，没有导入/构造硬件对象。

WBC 关节目标的角度按 rad、升降按 m 的消息约定使用；不能把 `move_waist` 服务边界的 cm 原样搬过来。手册第 5.7.2 节也分别用 `waist_pitch_joint_position: 0.2`、`waist_lift_joint_position: 0.3` 展示 WBC 命令。正式调用前仍核对实际固件/配置。

`lifetime` 是**指令有效期（秒）**：厂商手册规定超过有效期没有下一帧则停止运动。它不是“从起点到终点的执行时长”，也不能替代经验证的停止机制。

实现依据：SDK `motion_control.py:732`；协议定义 `genie_msgs_pb/msg/JointPositionControl_pb2.py`。

## 4. 如何让末端移动

### 4.1 原生单点末端运控

`set_end_effector_pose_control` 接受：

```text
control_group：名称列表，例如仅选择 left_arm
left_pose / right_pose：
    x, y, z, qx, qy, qz, qw
lifetime：有效期，秒
```

`left_arm=4`、`right_arm=8`、`dual_arm=12`；另有“手臂 + 腰升降/俯仰”的控制组。第一次研究/测试手臂不应无意选中带腰的组。厂商也提醒不要用此接口同时耦合腰俯仰和升降来假定同步响应。

这个接口没有 `robot_link` 参数，Python 实现也没有给消息设置可选参考坐标系；参考系须按机器人侧运控合同确认，不能把相机坐标直接填进去。

实现依据：SDK `motion_control.py:693`。输入四元数的有效性、目标范围和实际到位不由此函数完整验证。

### 4.2 显式参考系的轨迹接口

`trajectory_tracking_control` 的参数含义：

| 参数 | 内容 |
| --- | --- |
| `infer_timestamp` | 纳秒时间戳，与参考状态对应 |
| `robot_states` | 按 head、waist、arm 等分组的参考状态；按 SDK 状态合同传值 |
| `robot_actions` | 轨迹点列表；每点按 left_arm、right_arm 等部件给 action_data 和 control_type |
| `robot_link` | 目标参考坐标系，例如明确使用 `base_link` |
| `trajectory_reference_time` | 轨迹参考时间；不是单点接口的 lifetime，也不是到位 ACK |

左右手臂可分开列出；SDK 只为动作字典中出现的部件构建 RetargetInfo。两种主要控制格式：

```text
ABS_JOINT：每只手臂 7 个绝对关节角，rad
ABS_POSE ：每只手臂 [x, y, z, roll, pitch, yaw]，m / rad
```

`ABS_POSE` 的末端是 `arm_left_link7` / `arm_right_link7`；SDK 按 `xyz` 欧拉角生成四元数。它既不是上层的相机 rotvec，也不是单点末端函数要求的四元数字典。

其他类型的实际支持情况：

- `DELTA_JOINT`：关节增量字段；不能当绝对角度发送。
- `DELTA_POSE`：相对位姿字段；真实增量参考、重复发送的累计行为仍需结合参考状态/时间戳验证，不能用旧示例的无限循环试探。
- `END_SPEED`：末端线速度/角速度字段。
- `JOINT_SPEED`：这份 Python 实现只允许 chassis group，不能因为名字存在就用于手臂关节速度控制。
- `PASSIVE`：被动控制类型；不等于物理急停，也不是首次运动所需。

实现依据：SDK `motion_control.py:135`、SDK `motion_control.py:372`。

## 5. 状态、单位与到位判断

原生读取不需要 `RobotNode`：

- 双臂：`arm_joint_states()`，14 个 rad 与时间戳。
- 头：`head_joint_states()`，当前部署代码按 degree 返回处理；发给 `move_head` 前不能忘记输入要求 rad。
- 腰：`waist_joint_states()`，项目/示例反馈按 `[pitch_rad, lift_m]` 使用；不同于 `move_waist` 输入的 rad/cm。
- 末端：`get_motion_status()["frames"]`；同时检查 mode/error/collisions，而不只取 xyz。
- 整机：`whole_body_status()` 的控制、错误和 estop；需要确认已收到更新，protobuf 默认零值不是就绪证明。
- 夹爪：`gripper_states()` 原始值；不要套用上层策略 `0..120` 的假定作通用转换。

SDK 文档允许夹爪命令 `0..1` 或历史 `35..120`；当前实现对大于 1 的值执行 `(value-35)/85`，不做完整范围裁剪。开闭极性仍需看实际末端和固件，不能根据上层策略名字猜测。

“让机器人动到某处”至少需要判断：本次消息是否发出、状态是否继续更新、所选部件是否向目标运动、最终误差是否收敛、未选部件有无异常变化。`move_*` 返回和示例中的固定 sleep 都不是这些判断的替代品。

## 6. 模式和停止也属于底层接口

有两层不同的“模式”：

1. **GDK 应用模式**：手册区分 Copilot、自主开发、VR、空闲。VR 模式不支持普通 GDK 接口调用；这与代码是否成功构造 RobotDds 是两回事。
2. **WBC 运控模式**：`0=STOP`、`1=SERVO`、`2=PLANNING`。`set_motion_control_mode` 发布模式请求，不会替调用者确认成功。

不能通过循环切换模式来试图“使机器人动起来”，应先确认运行的是所需应用栈、目标部件已就绪、控制权唯一、模式与接口匹配。本轮没有查看实时模式或切换任何模式。

SDK `set_motion_stop()` 构造 MotionStop，`input_type=54`，发 `/wbc/motion_stop`。它不等待 ACK；须读新的运动状态和实际反馈确认。`shutdown()` 则只有 DDS 关闭，不发送 STOP。

底盘 `move_wheel` 没有在函数里实现命令超时和自动刹停；单点 WBC 的 lifetime 规则不能直接套到它上面。后续底盘试验必须单独核实持续发布、零速度和硬件停止行为。

## 7. 本机 SDK/示例里不能照抄的细节

| 项目 | 静态核对结果 | 后续处理 |
| --- | --- | --- |
| `RobotController.reactive_control` | 公共方法传入 robot_action/robot_link/lifetime，但内部函数首参多了 infer_timestamp；位置参数错位，正常字典会落到时间戳计算 | 不作为现成可用入口；需要独立修复/验证，不能直接调用测试 |
| 单点关节头腰值 | 注释写列表，实际 protobuf 为标量 double | 按消息字段类型构造，不抄错误示例 |
| 原生 `RobotDds.reset()` | 只有显式传入目标的部件才进入动作分支；所有参数 None 时不发动作 | 与上层任务 reset 区分；传目标时仍可能执行大幅运动 |
| 手臂绝对位置 topic | 手册部分表格写 `/hal/arm_command`，同册例子与本机 SDK 写 `/wbc/arm_command` | 以实际 SDK 配置和机器人部署核对，不盲发手册旧 topic |
| `ABS_JOINT.py` | 模块顶层就构造 RobotController/RobotDds | 不能为了查看函数而 import 该示例 |
| `DELTA_POSE.py` | 主程序无限循环发双臂增量，参考关节状态只在循环前读取 | 只学习消息结构，不执行作探测 |
| `robot_test.py` | arm 分支会先去预设位置，再向全零 q14 运动 | 它是运动演示，不是安全的只读自检 |

本轮没有修改 SDK 或执行这些示例。

## 8. 接下来要能够直接完成的基础能力

1. 不依赖相机/模型，读取带新鲜度信息的双臂、头腰、夹爪、WBC 和整机状态。
2. 明确选择一只手臂，构造关节保持目标或小幅关节目标，不附带动另一只夹爪。
3. 从真实当前关节角生成低速、有限长度的关节过渡，并用反馈确认结果。
4. 直接在明确的机器人参考系中发送单臂末端目标，不绕道相机动作向量。
5. 独立控制夹爪、头部、腰部；逐一处理各自单位、量程和结束条件。
6. 请求停止、确认状态更新和静止；对超时/错误不自动清错重试。
7. 底盘独立验证，不混入初次手臂实验。

目前完成的是这些接口的源码/消息/手册层理解，尚未做实机验证。后续按用户指定的部件逐项测试，所有新控制产物放在 `ag/`，不默认使用上层封装。
