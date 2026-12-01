# AGIBOT G1 executor bridge

This extension connects RPent's typed tools, state artifacts and memory to the persistent `gpt_g1` service. The planner can inspect feedback and images, execute a finite arm or gripper action, and decide the next step. The service generates trajectories and waits for feedback locally.

The default `--g1-backend mock` runs a synthetic pick/place fixture. `--g1-backend g1-readonly` creates only state/image subscriptions. Explicitly selecting `--g1-backend g1-control` enables native actuation. Connecting does not move, reset or switch modes. CLI and direct Toolkit use are supported; Dashboard, VLA and exploration are not advertised.

Use the robot project's Python interpreter through `--g1-python` and its root through `--g1-project`. Their defaults match this worktree layout. Keep RPent dependencies separate from the robot SDK environment. No additional RPent robot extra is required.

```bash
rpent --robot g1 --help
```

Existing RPent planner/model flags apply. The locally validated policy chain uses a scripted loopback model and the actual persistent mock service; it does not establish physical task success. G1 candidates stay local and retain exact model/calibration identities and validation scopes.

| Tool | Contract |
| --- | --- |
| `get_arm_pose` | Read the selected URDF wrist link7 pose in `base_link` and seven joint angles |
| `move_arm_joints` | Move one arm to seven absolute angles in radians |
| `move_arm` | Offset current link7 translation and orientation in `base_link`; meters and radians, with a joint-interpolated path |
| `set_gripper` | Send a normalized target and report settled feedback; optionally verify a measured `expected_raw` interval |
| `stop_motion` / `resume_motion` | Explicit shared-controller STOP / stationary STOP-to-SERVO requests with feedback confirmation |
| `run_pick_place` | Execute the mock fixture or a configured geometric grasp/place pipeline with its detectors |

Direct actions use current state, model limits and controller feedback. They do not require a camera/TCP calibration bundle, a full scene, or grasp/support detectors. Link7 is not an inferred fingertip TCP. A settled gripper does not prove grasp or target opening when no expected interval was supplied. Session cancellation interrupts an active action; `stop_motion` is a regular tool executed at the next available tool boundary.

After direct actions, `finish(assessment="agent_observation", ...)` records the planner's observed outcome. It does not change detector evidence, `solved()`, or recorded object-task verification. The default `assessment="executor"` still requires executor evidence for success. The new native CLI/tool path is tested through a real subprocess with simulated IO, including cleanup and read-only rejection; these tests do not move hardware.

The adapter deliberately uses a finite asynchronous skill protocol instead of RLinf Env reset/step semantics. RPent owns the client lifecycle; the robot child owns SDK connections and command-thread admission. Closing the client closes stdin, waits for child cleanup, and escalates process termination if necessary. Process termination is not physical stop confirmation.

G1 retains `RobotSpec.requires_operator_terminal=False`: this adapter has no automatic scene reset or terminal reset dialogue. The operator explicitly selects `g1-control` under the project's supervised hardware workflow. This setting does not affect other robot integrations or authorize automatic startup motion.

## 中文

本扩展通过独立进程连接 `gpt_g1` 常驻执行器。Agent 观察当前状态和图像，调用有限动作，读取结果后决定下一步；轨迹生成和反馈等待在本地完成。

默认 `mock` 使用合成场景；`g1-readonly` 只订阅真实状态和图像；显式选择 `g1-control` 开放实机动作。两个 Python 环境分开，连接不运动、不复位、不切换模式。支持 CLI 和 Toolkit，暂不提供 Dashboard、VLA 或探索。关闭时等待子进程退出；超时结束进程不代表机器人已确认停止。

基础工具包括 `get_arm_pose`、`move_arm_joints`、`move_arm`、`set_gripper` 以及显式 STOP/SERVO 操作。手臂增量控制 URDF link7，采用基座坐标下的 m/rad 输入和关节插值路径。基础动作保留模型限位和控制器反馈检查，不要求相机/TCP 标定、完整场景或抓持/支撑检测器。夹爪未提供 `expected_raw` 时只报告反馈稳定及实际开度，不推断抓持成功。运行中的动作通过会话取消来中断；`stop_motion` 是在工具边界执行的普通工具。

`run_pick_place` 保留完整几何抓放所需的检测条件。分步任务可通过 `finish(assessment="agent_observation", ...)` 保存 agent 的观察判断，该判断不改变独立检测证据、`solved()` 或任务验证字段。默认 `assessment="executor"` 仍要求执行器证据。G1 没有连接时复位和终端复位对话；沿用现场监督流程，由用户显式选择 `g1-control`，不额外加入终端确认门槛。

新增原生控制路径使用真实 JSONL 子进程和替代 IO 做离线验证，覆盖动作反馈、只读拒绝和退出；测试不执行硬件动作。任务经验保留模型、标定和验证范围，导入不会自动升级为物理已验证技能。完整用法见主工程 [G1 分步实机控制](../../../../docs/G1_DIRECT_CONTROL.md)，历史集成记录见 `docs/G1_AGENT_INTEGRATION_20261027.md`。
