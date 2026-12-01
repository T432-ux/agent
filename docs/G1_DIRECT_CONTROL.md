# G1 分步实机控制

`g1-control` 将 RPent 的有限动作工具接到 G1 常驻执行器。Agent 根据当前状态和图像选择动作，执行器生成轨迹、等待实际反馈，再把结果交回 agent。关节动作、腕部位姿增量和夹爪开合不要求相机标定、TCP 配置、完整场景或抓持/支撑检测器。

机器人 SDK 使用主工程 `.venv`，RPent 使用 `.venv-rpent`。现场沿用用户监督和物理急停值守的操作方式。选择 `g1-control` 允许后续工具发令；连接本身不运动、不复位、不切换模式。默认仍为 `mock`；`g1-readonly` 保留只读行为。

## 入口

在 `/home/lzf/workspace` 下启动原生 JSONL 服务：

```bash
bash scripts/g1.sh agent-serve --backend g1-control
```

启动后等待 JSONL 请求。可先读取状态，不发送运动命令：

```json
{"id":"state-1","tool":"observe_scene","arguments":{}}
{"id":"pose-1","tool":"get_arm_pose","arguments":{"side":"left"}}
```

通过 RPent 使用相同后端，先运行观察任务：

```bash
.venv-rpent/bin/rpent --robot g1 --g1-backend g1-control \
  --g1-instruction '读取当前状态和头部图像，报告手臂与夹爪状态，本次不要运动。'
```

沿用已有 RPent planner 配置。机器人动作由后续任务中的工具调用触发；无需传入 `--g1-geometry` 或 `--g1-perception`。

## 工具

| 工具 | 输入与作用 |
| --- | --- |
| `observe_scene` | 读取当前反馈；结果中保留部件状态和时间信息 |
| `get_camera_frame` | 读取选定相机图像；例如 `camera="head"` |
| `get_arm_pose` | 返回选定手臂的七个关节角，以及 URDF `arm_left_link7` / `arm_right_link7` 在 `base_link` 下的位姿 |
| `move_arm_joints` | `side` 与七个绝对目标角 `joint_positions_rad`；单位 rad |
| `move_arm` | `side`、三维平移 `delta_xyz_m`，可选旋转 `delta_rpy_rad`；在 `base_link` 下调整当前 link7 位姿 |
| `set_gripper` | `side`、SDK 归一化目标 `target_normalized`；可选实测反馈区间 `expected_raw` |
| `stop_motion` | 请求共享控制器 STOP，并确认选定手臂反馈静止；运行中的工具通过会话取消来中断 |
| `resume_motion` | 检查选定手臂、STOP 状态及双臂静止反馈后，显式请求共享控制器 SERVO；不复位、不发关节目标 |
| `finish` | 保存任务评估并结束本轮；`assessment="agent_observation"` 记录 agent 的观察判断 |

两种手臂动作使用原有速度、加速度、jerk、关节限位、控制器故障/碰撞反馈、跟踪误差和到位检查。轨迹和高频发令在本地执行；正常工具执行期间不需要模型续发。每次工具返回包含实际反馈事件和当前状态，失败会带 `error`。

`move_arm` 控制 URDF 腕部 link7，不假定它是指尖接触中心。平移单位为 m，旋转采用基座坐标下的 extrinsic XYZ 欧拉增量，单位 rad。到目标的路径在关节空间插值，不承诺笛卡尔直线。规划和执行期间检查腰部参考位姿变化。该工具沿用关节和控制器检查，不要求完整环境碰撞模型，也不将路径描述为已验证的全场景无碰撞路径。

`set_gripper` 未提供 `expected_raw` 时，完成表示新的反馈已稳定。结果包含动作前后原始开度、是否发生变化，以及 `target_position_verified=false`；不会推断毫米开度或抓持成功。提供实测区间时，必须同时达到该区间才完成。

## 自动抓放与任务评估

面包随机摆放实验使用[当前场景规划入口](bread_task_runner.md)，从本轮 RGB-D 重新生成抓取目标。2026-11-02 已取消任务脚本中约 82.5 厘米的经验中心距离拦截，以及旧入口相对历史面包位置的 10 厘米距离门槛、1.2 厘米高度差门槛和重试的位置区间门槛。82.5 厘米相关计算仅作诊断；候选仍须通过逆解和路径检查，搜索失败不直接等同于硬件物理不可达。

`prepare_pick_place` / `run_pick_place` 保留完整几何和检测器要求，供已配置的自动抓放流程使用。它们的前置条件不用于拦截上表中的独立动作。相机参数继续沿用 `config/robot.json` 指向的现有文件，启用实机控制不会启动标定。

Agent 完成分步动作并观察结果后，可以调用：

```json
{"status":"success","summary":"描述实际观察到的任务结果","assessment":"agent_observation"}
```

这会保存来源明确的任务判断。`solved()` 与执行历史中的 `object_task_success` 仍只反映独立检测结果；agent 的判断不改变它们。使用 `assessment="executor"` 声明成功仍需执行器提供任务证据。

## 验证范围

桌面整理第一个子任务的三路视频入口及数据目录约定见[桌面整理录像说明](G1_DESK_RECORDING.md)。

离线测试使用历史消息布局和替代传输，覆盖原生后端选择、JSONL 子进程、RPent 工具调用、关节/位姿/夹爪反馈、STOP/SERVO、只读拒绝、参数和反馈检查、结果保存及进程退出。测试不连接机器人，不代表已经完成实机抓放验收。

测试命令、结果及对应源码哈希见 [离线验证记录](reference/g1_direct_control_validation_20261028.json)。
