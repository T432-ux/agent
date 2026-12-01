# Gento 几何与抓放接入状态

2026-11-12 已接入并实机只读验证相机坐标下的表面点读取、局部手臂逆解、官方 URDF 网格碰撞预览和夹爪反馈判定。基础关节控制、模型工具帧位姿增量和夹爪命令无需安装外参或指尖标定，实机记录见 [基础控制验收](../observations/basic_control_20261112/acceptance.json)。完整视觉抓放尚未就绪：机器人内已检查的官方资料没有提供相机安装外参、实测指尖 TCP、开度和接触标定，当前也没有可验证目标物体的三维跟踪器。

## 官方资料的实际覆盖范围

| 项目 | 使用的机器人内资料 | 实际边界 |
| --- | --- | --- |
| GMSL 内参及头部双目内部变换 | S56 / SHW5G 设备 EEPROM | 内部 R/T 不能作为相机到机器人安装变换 |
| RealSense 内参与 RGB-D | 设备保存的内参、安装的 librealsense | 两台设备安装位置未确认；返回各自彩色光学坐标 |
| 手臂与工具坐标系 | Luna v3 680 官方 URDF 和 47 个碰撞网格 | `left_tool/right_tool` 是模型工具帧，不是实测指尖 TCP |
| 逆运动学 | 机器人安装的 Pinocchio 4.0.0 与官方 URDF | 适配层实现有界阻尼局部逆解，并非调用 Gento QP 核心求解器 |
| 碰撞预览 | 安装的 Coal 3.0.3 与官方 URDF | 检查 814 对网格；无手指、环境和连续碰撞认证 |
| 夹爪命令 | 生效的 `dm_gripper.yaml` 与官方 command mapping | `motor_rad=1.6*(1-u)` 是电机命令范围，不是物理开度或闭合标定 |

厂家的 QP [接口头文件](../reference/robot_install/marvin_qp_controller/include/marvin_qp_controller/qp_controller_core.hpp)、机型 [任务配置](../reference/robot_install/marvin_qp_controller/share/marvin_qp_controller/config/luna_v3_680/ik_tasks.yaml)、[碰撞配置](../reference/robot_install/marvin_qp_controller/share/marvin_qp_controller/config/luna_v3_680/collision_pairs.json) 已保留。其静态核心库引用 DAQP 符号；本次检查未找到独立 DAQP 库，未将其宣称为已接入的官方 QP 规划器。官方 SDK 的 `init_single_arm_config` 会读取控制器参数，不能当作无需控制连接的本地文件加载接口。

官方碰撞配置只列出左右 3、4 号臂 link 对 `Leg_J6_Link` 的四组关系。旧 SRDF 使用另一套 link/joint 名称，未套用到本机。新增预览用当前 URDF 网格，排除同一固定装配和直接相连关节的网格对，共排除 267 对。这是结构性排除规则，尚无厂家允许碰撞矩阵或实物验证。其余 814 对逐采样检查，不据此认证完整运动安全。

检索范围和仍缺数据见 [官方资料核对](../observations/official_gap_audit_20261112/report.json)。该记录说明已检查的位置，不代表证明机器人所有存储中绝对不存在其他交付文件。

## Agent 工具

四个工具已通过 RPent → 共享 AgentTools → GentoBackend 接入，`gento-readonly` 和 `gento-control` 均可读取：

- `geometry_status()`：返回已使用的官方来源和明确缺项。
- `get_rgbd_frame(serial)` 后调用 `localize_rgbd_pixel(capture_id, pixel_uv)`：使用机器人安装的 `rs2_deproject_pixel_to_point`，保留 Inverse Brown Conrady 的官方处理。返回所选可见表面点，不代表物体中心或抓取位姿。像素必须是 `[u,v]` 整数，检查图像边界、深度哈希、profile、时间与深度突变；观察总年龄限 10 秒。未标定安装变换时 `base_position_m=null`、`suitable_for_robot_motion=false`。
- `plan_arm_pose(side, position_m, quaternion_xyzw)`：输入 `base_link` 中的模型工具帧目标，距当前工具最多 3 cm / 0.15 rad；七关节各自偏离种子最多 0.15 rad，遵守官方 URDF 限位，其他关节固定。求解后对种子至终点的关节直线插值按最大 0.005 rad 间距检查碰撞。它返回计算预览，没有可执行 `plan_id`，`hardware_execution_ready=false`。
- `assess_gripper_state(side, target_normalized=None)`：返回电机位置、速度、扭矩和可选目标误差。单次低速读数不证明之前任务停稳；没有实测标定时开度为 `null`，接触和抓取认证为 `false`。

逆解计算在项目桥接的独立 Python 子进程执行；使用机器人现有库，不创建 ROS 节点或 SDK 控制连接。预览结果还与本地导入 URDF 的独立 FK 比较，位置/旋转差异大于 `1e-5` 时拒绝返回匹配认证。`move_arm` 现在提供单步当前位姿增量执行入口，逆解范围缩小到每关节 0.05 rad，经过本地独立 FK 和原有步长/速度检查后使用原关节执行器。模型工具帧基本动作不依赖相机安装外参或指尖 TCP；预览本身仍不返回可执行计划。详见 [控制接口](CONTROL.md)。

彩色配准深度经官方反投影得到相机系表面点；`rs2::align` 的深度重采样与遮挡边界仍会影响精度，不能用这些数值冒充外部量尺验证。点读取完成了相机系测量接口，目标物体识别、稳定跟踪、机器人系位姿与抓放成功检测尚未完成。

## 实际验证与闭爪复核

[RPent 实机只读验收](../observations/manipulation_20261112/live_tools/report.json)包含双侧目标逆解、814 对网格逐采样检查、非法远距目标拒绝、D435 / D455 新采集表面点、独立进程退出和运动计数。双侧以当前第 7 关节偏移 0.02 rad 的 FK 生成可达测试目标，只计算，没有下发；模型位置误差分别约 0.0022 mm / 0.0097 mm。这是数值一致性，不是实物定位精度。

[碰撞拒绝用例](../observations/manipulation_20261112/collision_rejection.json)使用软件生成的相撞关节姿态，实际检出网格相交并返回 `candidate_available=false`；机器人未到过这个姿态。它验证碰撞分支，不扩大手指或环境的检查范围。

重跑该只读验收：

```bash
cd /home/lzf/workspace/gento02
../.venv-rpent/bin/python -B scripts/check_manipulation_link.py \
  --output observations/new_manipulation_check
```

原真实模型闭爪任务仍为失败：[原始报告](../observations/live_agent_gripper_20261112/report.json)、[本次复核](../observations/manipulation_20261112/gripper_reassessment.json)、[前后图像](../observations/live_agent_gripper_20261112/before_after.jpg)。第二轮最后目标 1.1658157 rad，实测约 1.1015103 rad，误差约 0.0643054 rad 超过 0.05 rad，原记录 `gripper_goal_timeout`、`stop_confirmed=false` 保留。后续低速反馈和图像中的接近闭合，不改写该失败，也不能确定指尖接触、机械端点或抓取成功。

完整抓放还需要与本机对应的相机安装变换、指尖与夹爪尺寸/开度/接触标定、环境几何和目标物体跟踪。抓取成功必须有物体随夹爪持续运动的独立证据，放置成功必须有释放后物体在目标区域稳定停留的证据；当前 `finish` 仅认证执行器或观察任务，不接受物体抓放成功认证。
