# zhailinbo G1 工程复用核查

核查日期：2026-10-27。源工程：`/home/zhailinbo/ZJAY/RL/robot`。当前工程：`/home/lzf/workspace`。

有较多可复用实现，其中部分具有实机采样和小段运动记录；在本次可读并已检查的 G1 文件中，尚未找到足以认定为当前安装状态已完成独立物理验证的相机/TCP 标定，也未找到这套候选抓放流程已完成自主抓取、搬运、放置的完整验证证据。此前对当前工程缺口的描述，不等于原工程没有相关实现。

本次只读取源码、文档和历史报告，计算文件哈希，并在当前工程新增核查文档。没有启动源工程程序、连接机器人、执行运动或修改标定；没有复跑源工程测试。下列实机记录均为历史证据，不描述当前机器人状态。

**四项问题与已有实现**

| 问题 | 已找到的能力 | 已有证据 | 能否直接视为解决 |
| --- | --- | --- | --- |
| 相机三维定位与夹爪 TCP | 头部内外参、RGB-D 匹配、link7 到工具模型中心的完整刚体变换 | 相机参数存在；RGB-D 实机采样成功；TCP 坐标转换代数往返一致 | 不能。实机标定适用性、深度尺度、RGB-D 空间配准和实际夹指接触中心未验证 |
| 整臂及环境避碰 | FK/IK、限位、插值复核、URDF 几何对和桌面筛查、持物假设 | 5901 个姿态、239 组几何对的离线筛查报告 | 可以复用算法；还不是完整、实机验证的碰撞规划器 |
| 执行慢、观察与控制频繁往返 | 常驻观测缓存、原子反馈快照、逐回调监测、后台相机、分段执行 | 10 秒实机只读反馈验证；另有六段接近运动记录 | 这是最适合优先抽取的部分；原流程中的反复文件审核也会造成等待 |
| 抓取纠偏、抓牢确认及恢复 | 17 阶段状态机、视觉审查接口、异步策略线程、六轴力采样 | 流程代码、有限接近执行和静止力数据；未找到该流程完成自主抓放的证据 | 可复用组织结构；物体跟随、滑落、支撑和任务成功的自动检测仍待实现/验证 |

**1. 相机参数：已经复制过，但还不能称为实机验证标定**

源文件位于 [G1 资产目录](/home/zhailinbo/ZJAY/RL/robot/real_robot_g1/utils/agibot/G1)。逐文件 SHA-256 比较结果如下，完整哈希见 [核查数据](/home/lzf/workspace/docs/reference/zhailinbo_reuse_audit_20261027.json)。

| 文件 | 与当前 `assets/g1/` 相同 |
| --- | --- |
| `head_intrinsic.json` | 是 |
| `head_intrinsic_ours.json` | 是 |
| `head_extrinsic.json` | 是 |
| `head_extrinsic_ours.json` | 是 |
| `model.urdf` | 是 |
| `model.srdf` | 是 |

这些文件并非本次新发现的一套更准确参数。两版内外参的数值不同，文件没有相机序列号、适用分辨率、标定日期或验证误差。不能仅凭 `_ours` 后缀选定更可靠的一版；缺少这些记录也不等于参数必然错误。

[G1_CAMERA_ARM.md](/home/zhailinbo/ZJAY/RL/robot/ag/G1_CAMERA_ARM.md:196) 明确指出上述适用性缺口。[rgbd_eef_optimization.md](/home/zhailinbo/ZJAY/RL/robot/agent_policy/icl/rgbd_eef_optimization.md:70) 仍把深度 0.001 m 尺度、RGB-D 配准和图像对应头/腰姿态列为未验证条件。`real_robot_g1/utils/camera_intrinsics.py` 自述面向 GR1 RoboCasa/egoview，不能作为本机 G1 的标定结果。已检查的可读路径中未找到可靠的腕部相机实机标定闭环证据。

有价值的文件是 [capture_head_rgbd.py](/home/zhailinbo/ZJAY/RL/robot/agent_policy/capture_head_rgbd.py:77) 和 [depth_io.py](/home/zhailinbo/ZJAY/RL/robot/agent_policy/depth_io.py:41)：前者同时按序号和源时间戳匹配 RGB/深度；后者检查 Z16 编码、尺寸、字节长度和帧推进。

2026-10-08 的 [实机 RGB-D 报告](/home/zhailinbo/ZJAY/RL/robot/agent_policy/runs/lower_bay_head_rgbd_20261008_01/report.json) 记录 8 秒内 234 张彩色帧、233 张深度帧，选中一对序号相同、源时间差为 0 的 1280×800 图像，未发送命令。报告与当前采集脚本的哈希一致。但它同时记录 `depth_scale_verified=false`、`spatial_registration_verified=false`。这验证了采集/匹配，不等于毫米级距离精度或与机械臂反馈的曝光时刻同步。

复用建议：抽取解码、时间匹配和元数据保存，补充当前相机及安装状态的测量验证；不要通过把布尔字段改成 true 来代替标定。

**2. TCP：完整坐标变换可以复用，工具模型中心仍需与实物对应**

- [fastsim_center_tcp_delta.py](/home/zhailinbo/ZJAY/RL/robot/real_robot_g1/workspace/umi_fastsim_center_delta_20260717/tools/fastsim_center_tcp_delta.py:202)：构造 link7 到 FastSim 夹爪中心的旋转和平移，并提供双向位姿转换。
- [audit_omnipicker_bridge.py](/home/zhailinbo/ZJAY/RL/robot/agent_policy/audit_omnipicker_bridge.py:25)：核对元数据、转换来源和代数往返一致性。
- [历史核查结果](/home/zhailinbo/ZJAY/RL/robot/agent_policy/runs/onsite_preflight_20260922_1726/tool_bridge_audit.json)：保存左右侧 4×4 矩阵及验证边界。

左侧工具模型中心相对 link7 的平移约为 `[-2.481, -4.034, 146.362] mm`，平移向量长度约 146.439 mm，同时存在不可忽略的旋转。它不是简单的沿 Z 轴延长一个固定长度。完整矩阵的父坐标系为 `p3::arm_left_link7`，子坐标系为 `fastsim::gripper_l_center_link`。

报告明确记录：

```json
{
  "derivation_is_not_independent_physical_validation": true,
  "installed_tool_calibration_verified": false,
  "finger_contact_or_object_attachment_verified": false
}
```

本次核对了数学文件、元数据和审计程序与报告记录的哈希，均一致。可复用其坐标转换和检查方法，但还需确认当前夹爪安装、指尖、接触中心及开合状态与模型定义的对应关系。不能把很小的矩阵往返残差当成真实 TCP 的物理误差。

**3. 避碰：已经有较多离线工作，无需从零写起**

| 文件 | 可复用部分 |
| --- | --- |
| [arm_axis_math.py](/home/zhailinbo/ZJAY/RL/robot/ag/arm_axis_math.py) | URDF 运动学与坐标计算 |
| [optimize_rgbd_eef.py](/home/zhailinbo/ZJAY/RL/robot/agent_policy/optimize_rgbd_eef.py) / [verify_rgbd_optimization.py](/home/zhailinbo/ZJAY/RL/robot/agent_policy/verify_rgbd_optimization.py) | 分阶段末端路径、连续采样 IK、FK/插值复核 |
| [audit_rgbd_clearance.py](/home/zhailinbo/ZJAY/RL/robot/agent_policy/audit_rgbd_clearance.py:26) | 球/柱/盒模型、投影分离、桌面和持物支撑假设筛查 |
| [audit_level_clearance.py](/home/zhailinbo/ZJAY/RL/robot/agent_policy/audit_level_clearance.py) | 对调整后的候选轨迹复用上述检查 |
| [analyze_offline_model_overlap.py](/home/zhailinbo/ZJAY/RL/robot/agent_policy/analyze_offline_model_overlap.py) | 区分粗包围筛查告警与模型几何实际相交 |

[2026-09-23 clearance.json](/home/zhailinbo/ZJAY/RL/robot/agent_policy/runs/rgbd_level_clearance_20260923/clearance.json) 记录 5901 个采样姿态，`full_collision_validation_passed=false`。其缺项包括有限架体/开口、实际夹指和开合扫掠、完整自碰撞、连续扫掠、当前实测场景等。

[模型分析](/home/zhailinbo/ZJAY/RL/robot/agent_policy/icl/offline_model_analysis_20260923.md) 找到两组身体/肩部几何在模型中相交；SRDF 恰好排除了这些连杆对，但模型和配置适用性尚未确认。应核对几何与禁检配置，不能直接用禁检规则消除所有告警。模型相交不证明实体发生同等穿透。URDF 手部还是固定关节模型，左右各 18 个碰撞几何，未表达夹指开合。

复用这些检查能扩大到肩、肘、腕和持物的路径评估范围，仍需接入实际场景并验证模型，才能用于解决此次左臂靠头、退出和复位路径的问题。

**4. 执行效率：观测与反馈组件的实机证据最明确**

| 文件 | 已实现内容 |
| --- | --- |
| [robot_io.py](/home/zhailinbo/ZJAY/RL/robot/agent_policy/robot_io.py:112) | 常驻相机接收、带锁缓存和观测包；独立取最新帧并不自动意味着跨传感器同步 |
| [pencil_case_feedback.py](/home/zhailinbo/ZJAY/RL/robot/agent_policy/pencil_case_feedback.py:27) | 原子回调快照，位置与源时间戳一起读取，保留历史 |
| [pencil_case_arm_stream.py](/home/zhailinbo/ZJAY/RL/robot/agent_policy/pencil_case_arm_stream.py:15) | 逐个消费原始回调，避免用稀疏上层读数误判底层反馈中断 |
| [pencil_case_hardware.py](/home/zhailinbo/ZJAY/RL/robot/agent_policy/pencil_case_hardware.py:31) | 后台相机、分段运动、反馈到位、局部动力学检查 |
| [g1_monitor_server.py](/home/zhailinbo/ZJAY/RL/robot/agent_policy/g1_monitor_server.py:150) | 常驻遥测缓存与只读 HTTP 监视服务 |

2026-10-10 的 [反馈流实机报告](/home/zhailinbo/ZJAY/RL/robot/agent_policy/runs/arm_stream_monitor_validation_20261010_01/result.json) 在 STOP 状态只读采样约 10 秒：972 次 WBC 回调，962 次有效同步读数与原始帧匹配，位置/时间错配为 0；988 次读取中另有 26 次被拒绝。监测未报故障，零运动命令。有效读取与探针对比耗时 P99 为 0.525 ms，最大 25.379 ms，**不是完整控制循环耗时**。反馈、动力学和流监控三份源码均与报告哈希一致。

2026-10-12 的 [执行记录](/home/zhailinbo/ZJAY/RL/robot/agent_policy/runs/pencil_case_execute_20261012_02/result.json) 及 [交接文档](/home/zhailinbo/ZJAY/RL/robot/agent_policy/icl/pencil_case_execution_20261012.md:26) 记录六段接近、总路径约 70.82 mm、计划运动时长 20.48 s、1030 次左臂发布。夹爪命令为 0，`physical_task_complete=false`。最终在等待视觉审查时出现反馈超过 250 ms 不再推进并停止，不能把这一记录写成完整抓放成功。

原流程也存在效率问题：背景人员移动触发全幅图像变化，多次使已审查小段失效；`FolderReviewer` 通过文件等待外部审查响应。因此建议抽取长期连接、缓存、反馈监测和确定性分段执行，按当前项目约定重新组织接口，不整体搬入旧的逐段审批和历史故障特例。

[plan_pencil_case_reference.py](/home/zhailinbo/ZJAY/RL/robot/agent_policy/plan_pencil_case_reference.py) 还可参考示范轨迹与时间参数化。2026-10-14 的 [plan.json](/home/zhailinbo/ZJAY/RL/robot/agent_policy/runs/pencil_case_whole_reference_20261014_01/plan.json) 生成 24560 个 50 Hz 名义样本，总运动时长 491.18 s，不含检查等待和夹爪动作；它标注 `hardware_execution_ready=false`、`actual_grasp_or_place_verified=false`。这也说明直接复制旧参数不保证任务足够快。

**5. 闭环与抓取确认：现有框架需要接入真正的检测结果**

[pick_place_flow.py](/home/zhailinbo/ZJAY/RL/robot/agent_policy/pick_place_flow.py:34) 已描述接近、抓取、试提、持物运输、插入、承托、释放、退出和最终确认等 17 个阶段。`object_follows_gripper`、`no_slip`、`support_confirmed`、`object_on_target` 是要求外部提供的事实字段，不是文件内实现的视觉检测器。

[pencil_case_executor.py](/home/zhailinbo/ZJAY/RL/robot/agent_policy/pencil_case_executor.py:138) 负责调用 backend 与 reviewer。[FolderReviewer](/home/zhailinbo/ZJAY/RL/robot/agent_policy/pencil_case_executor.py:220) 等待助手/操作者写入审查文件。阶段框架值得复用，但这尚不能代替自动定位、滑落检测与抓取恢复。

[async_visual_pick_place.py](/home/zhailinbo/ZJAY/RL/robot/agent_policy/async_visual_pick_place.py:279) 有独立采集/推理线程、动作时效、视觉修正限幅和轨迹平滑，默认配置为采集 20 Hz、执行 100 Hz；这只是配置，并非本次验证的实测频率。它依赖 `openpi_client` 的远端策略和旧 `RobotEnv`，不等于当前 GPT 控制链已经具备该能力。其完成条件是闭爪后松爪、命令平移变化足够小并持续一段时间，未检查物体确实留在目标内，因此完成状态名不能单独作为成功证据。

另有值得利用的 [probe_arm_contact_feedback.py](/home/zhailinbo/ZJAY/RL/robot/agent_policy/probe_arm_contact_feedback.py)：从 `/hal/left_arm_data` 和 `/hal/right_arm_data` 采集 `force_data` 六轴原始值。2026-10-15 最终版本的 [实机报告](/home/zhailinbo/ZJAY/RL/robot/agent_policy/runs/pencil_case_contact_arms_20261015_02/summary.json) 在 5 秒中记录左侧 939 帧、右侧 938 帧完整、有限、非全零六轴数据，探针源码哈希一致。

该报告同时明确力的单位/坐标系、偏置、重力补偿和接触阈值未验证，`table_contact_detected=null`。它目前是可用的观测通道，尚不能称为已完成的接触控制器。[接触预检文档](/home/zhailinbo/ZJAY/RL/robot/agent_policy/icl/pencil_case_contact_preflight_20261015.md:24) 还指出旧硬件后端没有 effort 上升触发的接触停止逻辑。

**建议复用次序**

1. 优先抽取原子反馈快照、流监测、常驻相机缓存和 RGB-D 时间匹配，建立一次连接、多次读取/执行的本地接口，减少进程启动和 GPT 往返等待。
2. 以已有内外参和工具变换作为候选值，针对当前相机、分辨率、头腰姿态、夹爪安装完成实测对照，记录定位及 TCP 残差。准确性问题不能靠增加模型提示解决。
3. 复用 FK/IK 与整臂几何筛查，补齐实际夹爪、开合/持物包络和桌面、盒口几何，再接入接近、搬运、退出、复位路径。
4. 把阶段状态机接到自动目标定位和物体跟随/放置验证上；先记录六轴力，再验证其物理含义和判断阈值。GPT 负责目标、阶段及异常决策，本地执行器持续跟踪和反馈。

以上为复用建议，本次没有实施迁移，也没有恢复旧工程的整机告警拦截、反复场景审批或 VLA 依赖。

**搜索边界**

本次结论覆盖可读的 `ag/`、`agent_policy/` 相关代码/文档/运行报告，以及 `real_robot_g1/` 的 G1 参数、坐标转换和相关工作目录。`agent_policy/rpent_g1`、`agent_policy/rpent_g1_runs` 等路径不可读，未修改权限；因此不能断言未检查目录中绝对没有更新的标定或验证成果。
