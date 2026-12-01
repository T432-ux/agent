# Gento 接入现有 agent 的接口说明

现有 RPent agent 已通过共享 JSONL 执行器接到 Gento 官方 ROS 控制入口。Gento 后端、有限关节/夹爪技能、相机/RGB-D 输入和桥接程序位于本目录；G1 的代码、资源和运行环境继续位于 workspace 原位置。启动和操作见 [CONTROL.md](CONTROL.md)。

## 当前设备与配置来源

| 项目 | 已确认内容 | 本地依据 |
| --- | --- | --- |
| 型号 | Gento Luna v3 680 | `config/robot_snapshot/apex-core/applied/runtime_selected.json` |
| 主机 | `user@10.252.54.98`，Thor / ARM64 | `manifests/robot_files.json` |
| 控制器地址 | `6.6.7.190` | `config/robot_snapshot/apex-core/applied/robot_control.yaml` |
| SDK | 4.7.1 / ABI 4.7 | `reference/robot_runtime/sdk/sdk-manifest.json` |
| Core release | 1.1.7.4 | `reference/robot_runtime/release-manifest.json` |
| ROS | namespace `tj`，domain 24，CycloneDDS，机器人网卡 `mgbe0_0` | 生效 runtime 环境摘录 |
| HTTP / WS | `10.252.54.98:8080` | `config/robot_snapshot/api/` |
| 夹爪 | DM，bridge 模式，左右 `vcan0` / `vcan1` | `config/robot_snapshot/apex-tool/applied/dm_gripper.yaml` |
| 相机 | 头部 S56；腕部配置选择 SH5，但硬件驱动识别 SHW5G | `config/robot_snapshot/api/camera_config.json`、`observations/cameras_20261112/runtime.json` |

`10.252.54.98` 是计算主机 SSH/API 地址；SDK 的控制器目标来自 `robot_control.yaml`。本次没有验证工作站直连 `6.6.7.190` 的路由，也没有另建 SDK 控制会话。运动桥接运行在现有 `apex-robot` 容器中，使用 `/tj/control/user/joint_cmd_*` 和 `/tj/control/set_input`，复用官方驱动的唯一 SDK 连接。

Core 当前 applied revision 为 **7**，candidate revision 为 **9**，`pending_modules` 包含 `robot`。`config/robot_snapshot/apex-core/config.yaml` 保存的是候选配置；`applied/` 对应 `generated/current -> revisions/000007`。接入索引中的型号、ROS 环境和控制器地址取自生效配置。Tool applied revision 为 3，Camera 为 4。

## 可复用的 agent 部分

直接引用 workspace 中的现有实现：

- [agent_tool.py](../../src/gpt_g1/agent_tool.py)、[agent_runtime.py](../../src/gpt_g1/agent_runtime.py)：工具协议、任务执行、事件与取消。
- [g1_backend.py](../../src/gpt_g1/g1_backend.py)、[g1_transport.py](../../src/gpt_g1/g1_transport.py)：现有后端和通信接口的参考。
- [g1_kinematics.py](../../src/gpt_g1/g1_kinematics.py)、[g1_rgbd.py](../../src/gpt_g1/g1_rgbd.py)：运动学与 RGB-D 数据接口的参考。

Gento 的对应适配已经实现在 `gento_agent/backend.py`、`transport.py`、`skill.py` 和 `kinematics.py`，仅复用公共工具协议与执行器。上述 G1 后端/运动学文件仅用于接口参考，没有导入 Gento 路径。现有 G1 桌面任务的固定姿态、相机参数及夹爪量纲不属于 Gento 配置。

## 接口对应与单位

| 现有 agent 能力 | Gento 资料入口 | 适配要点 |
| --- | --- | --- |
| 读取状态 | SDK `get_rt_dict()` / `get_sg_dict()`；ROS `/tj/joint_states`；HTTP `/api/v1/robot/status` | 反馈时间、有效性、关节顺序及字段需按 Gento 定义解析 |
| 关节运动 | SDK `switch_to_position_mode()`、`runtime_set_joint_pos_cmd()`；`marvin_msgs` 消息和服务定义 | agent/URDF 使用 rad；SDK 手臂关节位置命令明确使用 degree |
| FK / IK / 末端位置 | 当前 URDF/MJCF、SDK 运动学接口、QP 配置 | base frame 为 `base_link`；末端为 `left_tool` / `right_tool` |
| 夹爪控制 | DM 生效参数、`command_mapping.hpp`、Tool/bridge 文档 | 输入归一化值先夹到 0..1；当前双侧 inverted=true，电机目标为 `1.6 * (1-u)`；电机角/速度/扭矩/温度字段与状态字已核对，小幅收拢方向已实测；指尖开度和接触未标定 |
| 相机/RGB-D | Camera 配置、运行接口、S56/SHW5G profile、官方标定索引 | 头部双目和腕部图像分别映射；内参需对应分辨率/缩放/翻转，深度注册与外参单独确认 |
| 停止/模式切换 | SDK `emergency_stop(obj_mask)`、Gento ROS/API 模式定义 | SDK 停止返回值为位掩码；G1 STOP/SERVO 与 Gento 模式值不能直接等同 |

SDK Python 入口为 `sdk/Gento-SDK-4.7.1/PYTHON_SDK/GentoRobot.py`，`ARM0` 是左臂，`ARM1` 是右臂。每臂实际 7 个关节、机身 6 个、头部 2 个，完整顺序和原始 URDF 限位保存在 `config/joint_mapping.json`。SDK 为头部预留的数组容量与 URDF 实际关节数不同，需按接口逐项处理。

URDF 中 `left_tool` / `right_tool` 经 `flange_L` / `flange_R` 上的固定变换定义。QP 的 `ik_tasks.yaml` 明确指出应使用 tool body，不能用同名零偏置 site 代替；迁移时保留中间法兰变换。模型工具坐标不等同于实测指尖 TCP。

`reference/robot_install/marvin_msgs/share/marvin_msgs/` 保存消息、服务与 IDL。ROS `MoveJ` 服务描述存在于包中，但实机服务图没有注册该服务。当前链路用官方 user 关节话题，其位置单位已通过官方源码与实测确认为 radians；不套用直接 SDK 手臂接口的 degree 单位。

`reference/robot_install/marvin_ros_control/share/marvin_ros_control/config/marvin_robot.srdf` 是随包保存的通用参考，其中有 14 个 link 名称不在当前 Luna URDF 中，因此没有将其设为当前模型 SRDF。当前型号的 QP collision pairs、velocity limits 和 IK tasks 位于 `reference/robot_install/marvin_qp_controller/share/marvin_qp_controller/config/luna_v3_680/`。

## 视觉资料与当前缺项

已保存 Camera 配置/API 响应、实际 applied 参数、运行节点参数、S56/SH5/SHW5G 官方 profile 和四路图像。以 [官方标定索引](../config/calibration/index.json) 为参数入口，详细来源与适用范围见 [相机参数说明](CAMERA_CALIBRATION.md)。

四路相机的 `official_intrinsics` 现已填入设备 EEPROM 参数：S56 模组 `I08291093` 含左右目等距鱼眼内参和双目 R/T；SHW5G 左右腕模组 `H130M-I08205664`、`H130M-I08205515` 各有独立八系数针孔内参。参数通过只读 V4L2 控件导出，依据固定版本厂家 sgMIX 头文件解析，并逐块通过 CRC 校验。S56/SHW5G profile 中 `calibration.enabled=false` 仅说明该 profile 未启用校正，不代表设备内没有标定。

当前 `head_left` 对应 EEPROM 右目，`head_right` 对应 EEPROM 左目，话题方向的变换需取原厂 R/T 的逆。此映射通过固定参数的四种候选组合验证：选中图像源时间戳差 1.274 ms，401 组特征的纵向误差中位数 1.008 px。报告和双目/四路校正样张在 `observations/gmsl_calibration_check_20261112/`。这不是曝光同步或深度精度认证。

已用机器人安装的官方 RealSense C SDK 导出本机 D435、D455 的内参、深度比例和设备内部变换，并使用官方 C++ SDK 实读两台 RGB-D、配准到各自彩色图。共享 agent 与 RPent 已支持按设备序列号读取，物理安装位置仍未确认。采集使用当前实际流内参，历史示例 profile 不作为当前内参。尚未找到任一相机光学坐标系到机器人 link 的安装外参，不能由设备内部变换补足。

相机宿主服务 `apex-camera.service` 实际是 `active/running`，四路 H.264 在约六秒内各收到 179–181 条消息，均解码出 1280×720 样张。`/etc/apex/modules.d/camera.yaml` 却选择 `apex-camera-docker.service`，后者失败；旧 API 的 `failed/stopped` 是该执行器选择差异造成的。此前将其解释为全部相机停止不准确。已保留原始 API 快照，并用 `observations/cameras_20261112/runtime.json` 补充实际状态；机器人配置没有修改。

当前 `head_depth=false`、`publish_depth_raw=false`，四路节点没有有效深度源，未发现 `/camera/` 下的 `CameraInfo`。四路 H.264 已接入 `get_camera_frame`；两台独立 RealSense 通过 `get_rgbd_frame` 读深度。二者不能混为同一图像/深度对；依赖机器人三维坐标的抓取仍需安装外参和实测验证。

本轮已实际收到 22 个关节及双侧夹爪反馈和错误码消息；`/tf_static` 只包含模型固定变换，相机相关项仍只有 `Head_J2_Link → eyes_link`。导入的历史 Tool runtime `feedback_verified=false` 保留原样；最新电机位置/速度/扭矩/温度与状态字验证结果另见 `config/robot.json` 和扩展验收。收到反馈本身不证明接触或抓取成功。早期 `left=100, right=100` 的原始证据保存在 `observations/gmsl_calibration_check_20261112/robot_state_and_tf.json`。随后用户确认电源已开启，官方 `clear_fault` 一次清除锁存故障，并以当前位姿进入官方关节阻抗模式。基础实机动作证据见 `observations/control_20261112/acceptance.json`。后续夹爪、视觉、RGB-D 和控制回归证据见 `observations/extension_20261112/acceptance.json`。

## 校验及导入方式

`python3 scripts/verify_bundle.py` 检查机器人/夹爪官方导入文件、359 个 SDK 文件及 SDK 压缩包；解析 URDF 的连通树、47 个网格引用和四份 MJCF/include；加载本机对应架构的 SDK 并读取版本。同时核对相机证据哈希，将 648 组 RealSense 内参与 32 组内部变换逐项对照官方 CLI，并检查 GMSL EEPROM CRC、厂家参考文件哈希、图像核对报告和当前参数索引。`python3 -m unittest discover -s tests -v` 验证单比特损坏、截断数据、非法旋转以及单目未写入的双目区域。报告为 `manifests/verification.json`。

重新收集时可使用 `scripts/import_robot_files.py`，配合 `manifests/robot_import_plan.json`、`camera_tool_import_plan.json`、`official_camera_import_plan.json`。脚本按清单只读远程文件，先暂存并校验，再写入本目录；目标已有不同内容时拒绝覆盖。受权限保护的 applied camera 参数通过已认证 SSH 终端用 sudo 读取，单独记录来源与哈希。SSH 使用本目录中经用户核实的公开主机密钥，密码不保存在目录内。导入 manifest 记录原路径、解析后的 release 路径、大小和 SHA-256。厂家夹爪客服资料保存在 `reference/gripper_support/`，只作参考，未运行其升级脚本或安装 DEB。

离线校验只说明材料完整和 SDK 可本地加载。独立实机验收包括左右腕 0.01 rad 往返、取消、断连看门狗和 RPent 工具原位保持，记录在 `observations/control_20261112/`；没有把这些结果标成视觉抓放或通用物体任务成功。

## DM 夹爪状态与实机限制

安装的官方程序把 DM 回复高四位原样写入 `_err` 话题。通过官方二进制反汇编、原始反馈、一次官方 enable/reset 前后对照确认：`0` 是未使能，`1` 是正常使能。`reference/gripper_support/protocol_reference.json` 另记录固定提交的 i2rt DM 协议交叉参考；它不是 Gento 厂家文档，不能取代实机证据。

本项目通过官方 ROS 话题给目标，未发送原始 CAN 帧，未调整现有 `kp=3`、`kd=0.12`、反向映射等参数。左右分别完成零目标 → `0.08 rad` 目标 → 零目标，小幅收拢和电机反馈已经确认；零目标返回的实测位置约为左 `0.0414`、右 `0.0307 rad`，在当前 `0.05 rad` 到位容差内，并非精确恢复初始开度。早期误把 disabled 状态当正常的记录明确从验收中排除。
