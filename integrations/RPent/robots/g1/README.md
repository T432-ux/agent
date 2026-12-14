# AGIBOT G1 executor bridge

This extension connects RPent's typed tools, state artifacts and memory to the persistent `gpt_g1` service. The planner can inspect feedback and images, execute a finite arm or gripper action, and decide the next step. The service generates trajectories and waits for feedback locally.

The default `--g1-backend mock` runs a synthetic pick/place fixture. `--g1-backend g1-readonly` creates only state/image subscriptions. Explicitly selecting `--g1-backend g1-control` enables native actuation. Connecting does not move, reset or switch modes. CLI and direct Toolkit use are supported; Dashboard, VLA and exploration are not advertised.

Use the robot project's Python interpreter through `--g1-python` and its root through `--g1-project`. Their defaults match this worktree layout. Keep RPent dependencies separate from the robot SDK environment. No additional RPent robot extra is required.

```bash
rpent --robot g1 --help
```

Existing RPent planner/model flags apply. The local experiments use scripted planners and a local vision-language model with a persistent mock service. Physical task success requires separate evidence. G1 candidates stay local and retain exact model/calibration identities and validation scopes.

| Tool | Contract |
| --- | --- |
| `inspect_pick_place` | List registered role IDs and, on G1, unmet geometry prerequisites |
| `get_rgbd_view` | Return a native PNG and frame ID. Optional `queries` find and measure up to four roles in this view |
| `find_object` | Use a pixel, RGB color or earlier appearance reference. Check each status and the age of the frame |
| `measure_rgbd` | Measure 1–8 boxes in native pixels, with a separate result for each visible surface |
| `refine_object` | Reacquire up to four candidates in a newer frame from the same camera |
| `segment_object` | Query the optional local SAM3 service by text or point. Only its top mask per query is measured |
| `get_arm_pose` | Read the selected URDF wrist link7 pose in `base_link` and seven joint angles |
| `move_arm_joints` | Move one arm to seven absolute angles in radians |
| `move_arm` | Offset current link7 translation and orientation in `base_link`; meters and radians, with a joint-interpolated path |
| `set_gripper` | Send a normalized target and report settled feedback; optionally verify a measured `expected_raw` interval |
| `stop_motion` / `resume_motion` | Explicit shared-controller STOP / stationary STOP-to-SERVO requests with feedback confirmation |
| `run_pick_place` | Execute the mock fixture or a configured geometric grasp/place pipeline with its detectors |

For the mock backend, `--g1-mock-scene ../../docs/examples/generic_scene.json` selects an alternate fixture when running from `integrations/RPent`. Only mock roles with a single candidate can omit an ID. Native tasks require explicit registered IDs. The service still checks a new observation before preparing a plan.

For a visual simulation, use `--g1-mock-scene ../../docs/examples/visual_tabletop.json`, `--g1-instruction` and `--g1-mock-vision image|rgbd|ranked|described`. The default visual tools are `look`, `place_object` and `finish`. Each new image replaces previous references. Choose `inside`, `left_of` or `right_of`. Set `--g1-mock-transfers` to the number of ordered transfers (1–4), `auto` for a model-declared sequence or `stepwise` for up to four decisions without a supplied count. With `--g1-mock-refresh`, a nonfinal success or a stale-scene rejection can include the next view. On a failure after dispatch, stop and report. For similar colors, `--g1-mock-source-order` or `--g1-mock-target-order` must reflect a user-provided spatial qualifier. The service checks that it has a unique measured match. Visual mock references cannot be used on native backends.

Use `--g1-mock-vision described --g1-mock-transfers compose` with [the motion example](../../../../docs/examples/visual_motion.json) to enable a fourth tool, `act`. Supply one current source reference and an ordered path of up to eight increments per grasp. Use positive millimeters with a direction or match one measured coordinate with `align` and `target_ref`. Each step checks the observed body position. Guide limits come from the registered scene. A successful executor result still needs independent comparison with the requested path. See [examples and scoring](../../../../docs/FAST_RUA.md#组合相对运动和搬放).

In composed mock views, `surface_base_mm` describes the visible surface in the robot base frame. `graspable_vertical_order` shows both height extremes for height-related prompts or when no fixed instruction is available. It excludes containers. A tie within 5 mm leaves the corresponding reference empty. Capture times and retries are recorded in `visual_captures`.

Non-interactive text mocks check for positive evidence of each proposed role in the instruction, including optional scene aliases. In composed mocks, `constraint_conflict` flags an absent appearance or warns about a travel limit. When an explicit single grasp has multiple steps, `one_grasp` can reject an incomplete path before dispatch. These language checks cover a limited set of English and Chinese phrases. They do not establish that a proposed trajectory matches the instruction. The executor also verifies measured alignments against registered landmark coordinates at the relevant waypoints and after release.

With `described`, check `source_refs` for movable objects, `inside_refs` for placement inside a container and `landmark_refs` for side placements. A mark with a null ref requires a different selection or clarification. In a batch API run, `--g1-mock-initial-view` optionally attaches one read-only observation to the first request. This is separate from mid-task refresh. Both options default to off. The API planner omits `read_image` in visual mock mode. Inspect `api_cycles[].offered_tools`, `returned_tools` and `tools` for the menu, model proposals and G1 calls respectively.

The RGB-D tools accept `compare=true` for same-frame comparisons of multiple visible surfaces. Use queries with `get_rgbd_view` when requesting this option. Check `comparison.available`, individual statuses and freshness. A tied extreme is null. The optional `color_hint` is an estimate from the measured pixels. See the [paired model experiments](../../../../runs/g1_visual_agent_20261213/RESULTS.md) for measurement limits and examples.

Use `--g1-mock-fault grasp_miss` or `--g1-mock-fault delayed_grasp_evidence` to exercise a failed grasp or a local feedback retry in simulation. The adapter rejects these options on native backends.

Enable `--g1-rgbd` only with a native camera backend. `--g1-sam3-port PORT` additionally opts in to an existing SAM3 service on the local loopback interface. The adapter keeps original PNGs and sends bit-packed masks to the executor. Agent queries use `[u,v]` and half-open boxes. A unique component or a top-ranked mask does not establish identity. Surface measurements use color optical coordinates in meters. Check `base_link_preview.available` for an optional read-only transformation from the captured view. Use `support_box_px` with `get_rgbd_view` queries or `measure_rgbd` regions to estimate signed distances to the surrounding plane. Positive values point toward the camera. Check freshness and `support_plane.available`. Keep these estimates separate from registered tracks, TCP poses and motion targets.

The API planner accepts `--g1-image-budget N`. One keeps only the newest inline tool image. Larger budgets keep the first and the most recent images in the current history, preserving textual results. The default adds no image cap. `--g1-eval-label` separates experimental conditions without changing the task. See [G1 harness and evaluation](../../../../docs/FAST_RUA.md) for the offline scripts, `g1_trace.json`, `g1_metrics.json` and the per-run metrics archive. Model timings include the request handler and streaming. Missing SDK timings remain unavailable.

Direct actions use current state, model limits and controller feedback. They do not require a camera/TCP calibration bundle, a full scene, or grasp/support detectors. Link7 is not an inferred fingertip TCP. A settled gripper does not prove grasp or target opening when no expected interval was supplied. Session cancellation interrupts an active action; `stop_motion` is a regular tool executed at the next available tool boundary.

After direct actions, `finish(assessment="agent_observation", ...)` records the planner's observed outcome. It does not change detector evidence, `solved()`, or recorded object-task verification. The default `assessment="executor"` still requires executor evidence for success. The new native CLI/tool path is tested through a real subprocess with simulated IO, including cleanup and read-only rejection; these tests do not move hardware.

The adapter deliberately uses a finite asynchronous skill protocol instead of RLinf Env reset/step semantics. RPent owns the client lifecycle; the robot child owns SDK connections and command-thread admission. Closing the client closes stdin, waits for child cleanup, and escalates process termination if necessary. Process termination is not physical stop confirmation.

G1 retains `RobotSpec.requires_operator_terminal=False`: this adapter has no automatic scene reset or terminal reset dialogue. The operator explicitly selects `g1-control` under the project's supervised hardware workflow. This setting does not affect other robot integrations or authorize automatic startup motion.

## 中文

本扩展通过独立进程连接 `gpt_g1` 常驻执行器。Agent 观察当前状态和图像，调用有限动作，读取结果后决定下一步；轨迹生成和反馈等待在本地完成。

模拟桌面使用 `--g1-mock-scene ../../docs/examples/visual_tabletop.json`、`--g1-instruction` 和 `--g1-mock-vision image|rgbd|ranked|described`。默认开放 `look`、`place_object` 和 `finish`，支持放入、左侧、右侧三种关系。`--g1-mock-transfers` 可指定 1–4 步、用 `auto` 预报关系序列或用 `stepwise` 自行决定何时结束。每次取图都要更新引用，`--g1-mock-refresh` 可在下一步前或旧场景被拒绝时直接带回新视图。已下发的执行失败后应停止。相近颜色有歧义时，可用 `--g1-mock-source-order` 或 `--g1-mock-target-order` 传入用户指定的空间限定，服务会复核匹配是否唯一。模拟引用仅在模拟会话中有效。

`--g1-mock-vision described --g1-mock-transfers compose` 额外开放 `act`。用当前物体引用和至多八段相对位移表达一次抓持路径。可以用方向加正毫米数，也可以用 `align` 和 `target_ref` 对齐一个坐标。每段都核对物体实测位置，导轨限位来自场景注册。执行结果与用户目标分开评分。见[组合路径与评分示例](../../../../docs/FAST_RUA.md#组合相对运动和搬放)。

组合视图中的 `surface_base_mm` 给出可见表面在基座坐标系中的毫米读数。识别到高低比较或没有固定指令时，`graspable_vertical_order` 同时展示可抓物的最高和最低顶面，排除容器。多个候选距同一极值不足 5 毫米时，该引用为空。取图时间和重取次数保存在 `visual_captures`。

非交互文字模拟核对指令中每个角色的依据，场景可以提供别名。组合模式中的 `constraint_conflict` 提示外观不匹配或可能超出行程。`one_grasp` 能在下发前拒绝部分不完整的单次抓取路径。这些语言检查只覆盖有限的中英文表述，仍需独立检查指令和轨迹是否一致。执行器还会在对应路径点及松手后，用注册参照物的坐标复核对齐误差。

原生 RGB-D 测量默认用彩色相机光学坐标和米。检查 `base_link_preview.available` 后才可读取同帧的只读基座预览。`get_rgbd_view` 带查询或 `measure_rgbd` 带区域时，可附上 `support_box_px` 估计表面离周边平面的有符号距离。先检查时效和 `support_plane.available`。正方向朝相机，结果不能作为真机运动目标。

`described` 模式分别通过 `source_refs`、`inside_refs` 和 `landmark_refs` 说明可选的物体、容器和侧放参照。引用为空时需换选或请求澄清。非交互 API 模式可用 `--g1-mock-initial-view` 在首次请求中附上一次只读观测。它与中途附图分别控制，默认均关闭。视觉模拟下 API 不再附加 `read_image`。在 `api_cycles` 中，`offered_tools`、`returned_tools`、`tools` 分别记录给模型的菜单、模型提出的调用和实际进入 G1 的调用。

多个表面可用 `compare=true` 在同一帧比较，取图时需同时传查询。检查是否过期、逐项状态和 `comparison.available`。相近的极值返回空值。`color_hint` 来自可见像素的估计。见[本地模型对照和使用示例](../../../../runs/g1_visual_agent_20261213/RESULTS.md)。

默认 `mock` 使用合成场景；`g1-readonly` 只订阅真实状态和图像；显式选择 `g1-control` 开放实机动作。两个 Python 环境分开，连接不运动、不复位、不切换模式。支持 CLI 和 Toolkit，暂不提供 Dashboard、VLA 或探索。关闭时等待子进程退出；超时结束进程不代表机器人已确认停止。

在 `integrations/RPent` 下使用 `--g1-mock-scene ../../docs/examples/generic_scene.json` 可以切换合成场景。`inspect_pick_place` 列出已注册的物体与容器，真机还会列出缺少的几何条件。只有 mock 允许省略候选唯一的角色 ID。真机需明确指定两个 ID，规划前重新观测。

使用 `--g1-mock-fault grasp_miss` 或 `--g1-mock-fault delayed_grasp_evidence` 可在模拟中验证夹空和本地复核。原生后端拒绝这些选项。

原生相机后端加 `--g1-rgbd` 后，`get_rgbd_view` 返回原图和帧 ID，已知颜色时可随 `queries` 一次测量最多 4 个角色。`find_object` 接受像素、颜色或上一帧的候选引用，`measure_rgbd` 一次测量 1–8 个框，`refine_object` 在同相机新帧中复测。模型使用原图 `[u,v]` 像素坐标和左闭右开框。显式添加 `--g1-sam3-port 端口号` 才会启用 `segment_object`，向本机已有的 SAM3 服务发送图像，用返回的第一候选掩码查询原图深度。请检查每项状态和帧龄。候选未验证身份，三维值以彩色相机光学系的米为单位，不能替代注册轨迹、TCP 位姿或运动目标。

API 模式下，`--g1-image-budget 1` 仅保留最近一张工具图，较大预算保留当前历史中第一张和最近若干张，文字结果保留。默认不另加图像上限。`--g1-eval-label` 可为同任务的不同实验分组。请求用时包含流式返回，缺失的 SDK 计时保持为空。离线脚本、`g1_trace.json`、`g1_metrics.json` 和每次运行的归档见 [G1 Harness 与评估](../../../../docs/FAST_RUA.md)。

基础工具包括 `get_arm_pose`、`move_arm_joints`、`move_arm`、`set_gripper` 以及显式 STOP/SERVO 操作。手臂增量控制 URDF link7，采用基座坐标下的 m/rad 输入和关节插值路径。基础动作保留模型限位和控制器反馈检查，不要求相机/TCP 标定、完整场景或抓持/支撑检测器。夹爪未提供 `expected_raw` 时只报告反馈稳定及实际开度，不推断抓持成功。运行中的动作通过会话取消来中断；`stop_motion` 是在工具边界执行的普通工具。

`run_pick_place` 保留完整几何抓放所需的检测条件。分步任务可通过 `finish(assessment="agent_observation", ...)` 保存 agent 的观察判断，该判断不改变独立检测证据、`solved()` 或任务验证字段。默认 `assessment="executor"` 仍要求执行器证据。G1 没有连接时复位和终端复位对话；沿用现场监督流程，由用户显式选择 `g1-control`，不额外加入终端确认门槛。

新增原生控制路径使用真实 JSONL 子进程和替代 IO 做离线验证，覆盖动作反馈、只读拒绝和退出；测试不执行硬件动作。任务经验保留模型、标定和验证范围，导入不会自动升级为物理已验证技能。完整用法见主工程 [G1 分步实机控制](../../../../docs/G1_DIRECT_CONTROL.md)，历史集成记录见 `docs/G1_AGENT_INTEGRATION_20261027.md`。
