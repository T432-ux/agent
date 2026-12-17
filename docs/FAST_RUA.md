# G1 Agent 的通用任务、三维感知与决策评估

Agent 可以在一个会话中取图、测量多个角色、换帧复核，再决定是否使用已注册的抓放技能。只需查询空间关系时，可以停在测量结果这一步。

**5090 当前进度**　[接手说明](agent-rua/HANDOFF_5090.md#本机进展)汇总第三阶段的[外部变化与恢复](agent-rua/stage3_5090/RESULTS.md)和第四阶段的[LIBERO 迁移](agent-rua/transfer/RESULTS.md)、[流式控制对照](agent-rua/stream/RESULTS.md)、[实拍腕部反馈](agent-rua/wrist/REPRODUCE.md)。需要试用六轴按键、夹爪、执行中改口时，见[本机模拟控制台](agent-rua/stream/CONSOLE.md)。下文保留原有 G1 工具和历史测评入口。

第二阶段已在合成桌面上实测本地视觉语言模型。先看[同模型对照与失败分析](../runs/g1_visual_agent_20261213/RESULTS.md)，再看[如何运行多步任务](#模拟桌面上的多步任务)。下方原有的脚本回放和合成帧测量单独统计。

第三阶段把有序位移、视觉对齐和搬放放进同一个决策循环。可查看[原版同机对照与新布局首测](../runs/g1_baseline_20261214/RESULTS.md)、[46 条回归](../runs/g1_baseline_20261214/latest.html)、[三物体深度首测](../runs/g1_baseline_20261214/triple.html)和[新布局首测的失误](../runs/g1_baseline_20261214/transfer.html)。这些离线报告可按任务类型和失败情况筛选，各组的样本量见图中的 n。

[打开第一阶段离线评估报告](../runs/harness_offline_20261212/harness-report.html)。可切换 11 项指标和 P50 / P95，展开每个条件查看工具用时、失败原因和执行证据。报告只嵌入汇总数据，无外部脚本或网络请求。

[测试记录与缺失样本清单](../runs/harness_offline_20261212/VALIDATION.md)列出了验证环境、回归结果、正式实验数据及未能复跑的历史场景。

第四阶段的[实测进度](agent-rua/PROGRESS.md)汇总了三种部署的自主选工具结果、双臂仿真、视觉与语音反馈。可查看[一次先放错目标再自主纠错的双视角回放](agent-rua/unified/inspector/revisit/example/recovery.mp4)。

## 与 Fast-RUA 的对应关系

[Fast-RUA v1 第 3.1 节](https://arxiv.org/html/2612.06021v1#S3.SS1)描述了同一会话中的多工具组合、变量复用和视觉历史管理。[第 4.2、4.3 节](https://arxiv.org/html/2612.06021v1#S4.SS2)把决策延迟定义为提交观测到收到完整工具调用的时间。论文在 RoboLab-120 上报告，未做后训练的基座使用完整 Harness 后，成功率从 5.4% 升至 20.0%。该对照同时改变了一组接口，无法确定某个函数的独立贡献。

| 原有瓶颈 | 本工程的修改 | 能据此验证的范围 |
|---|---|---|
| 示例、默认提示和模拟场景依赖特定名称 | 默认场景移入配置。策略按角色绑定，RPent 和命令行共用解析器 | 替换实体 ID、位置、尺寸和排列顺序，验证选择、拒绝及模拟执行 |
| 记号笔、橡皮的深度处理散在各任务内部 | 提取可见表面的主轴与范围计算，新增统一的原生图、搜索、测量和复测接口 | 复用几何计算，保留各任务原有的检测、接触与放置条件 |
| 多个角色要反复查询，旧视图容易与新深度混用 | 帧 ID 绑定 RGB、深度与流配置，支持同帧批量查询和新帧复测 | 可检验深度空洞、目标移动、歧义、时间戳停滞与帧失效 |
| 只有执行器的阶段计时 | 按轮记录 API 请求、工具调用、输入输出量、执行证据和失败原因 | 区分模型请求、工具等待、动作执行、独立验证与缺测 |

这里采用有类型的工具，组合能力包括一次取图并测量多个角色、一次复测多个候选、一次执行本地完整技能。没有开放任意 Python 执行。没有复现论文的 SFT、在线 RL、RGB 单目几何回退或真机速度。文中的阈值均为本工程初值。

## 1. 让同一技能处理不同物体

在 Linux 项目根目录、G1 的 Python 3.10 环境中运行以下命令。默认 mock 不连机器人。

```bash
export PYTHONPATH=src:vendor/python
python -m gpt_g1 agent-demo
python -m gpt_g1 agent-demo --mock-scene docs/examples/generic_scene.json
python -m gpt_g1 agent-demo --mock-scene docs/examples/generic_scene.json --fault grasp_miss
```

第一条示例使用 [默认场景](../config/mock_scene.json)。第二条使用 [替换场景](examples/generic_scene.json)，容器排在物体前面，执行目标为 `part_17 → tray_A`。第三条注入夹空，预期在抓持验证时失败并返回非零退出码。9 条模拟命令和 7 个阶段属于该场景下启用回位的成功路径。

- 场景采用 `g1-mock-scene-v1`，包含 1–64 个实体。每个实体提供互不重复的 `entity_id`、`kind`、三维位置 `position_m` 和正的三维尺寸 `size_m`，长度单位是米。角色为 `graspable` 或 `container`。ID 与查询标签可使用 1–128 个英文字母、数字、点、下划线和短横线。
- `inspect_pick_place()` 列出当前注册的 `object_ids` 和 `target_ids`。原生 G1 还返回 `missing`。需要完整状态时用 `observe_scene()`。实际会话是否能下发命令看 `can_command` 和后端。
- 非交互文字模拟检查提议中两个角色的正向文字依据。可以使用完整 ID、场景中可选的 `aliases`，或无修饰的角色描述，例如“唯一的容器”。缺少依据时返回 `unresolved_roles`，重复观察同一批角色会提示 `unchanged_roles`。直接提交已有 ID 也要通过预检。默认模拟场景为旧示例补充了中文名称，新增物体无需注册任务函数。此处仅支持有限的中英文表述，修饰、否定、指代或别名歧义仍可能造成误判。
- 只有模拟场景允许省略候选唯一的角色。多个候选、缺少角色、选错角色或物体装不下，都会在执行前拒绝。RPent 的 `prepare_pick_place` 只预览，`run_pick_place` 会重新读取场景、准备计划并等待终态。需要消歧时显式给出 `object_id` 和 `target_id`。命令行可用 `--intent` 指向以下 JSON。

```json
{
  "task": "pick_and_place",
  "object_id": "part_17",
  "target_id": "tray_A",
  "constraints": {"allowed_parts": ["left_arm", "left_gripper"], "return_to_start": true}
}
```

原生抓放要求显式注册的物体、容器及对应的标定、工具、碰撞和独立检测条件。图像中的 `candidate_id` 不能直接替代场景 ID。视觉结果不更新物体完整边界、容器内腔、TCP 或执行许可。现有物体专用检测器和运动约束继续生效。更换物体后仍需验证真实的抓持条件和接触几何。

### 为什么搬放只给模型三个入口

[G1 工具注册表](../integrations/RPent/robots/g1/toolkit.py)控制模型有哪些决策可选。[API 适配器](../integrations/RPent/rpent/planner/api_loop.py)负责把函数及终止工具交给模型。下表按本项目当前版本的 RPent API 规划器统计，未接 SAM3，包含 `finish`。

| 配置 | G1 注册数 | API 提供数 | 用法 |
|---|---:|---:|---|
| 普通视觉模拟 | 3 | 3 | 使用 `look`、`place_object`、`finish`，不追加文件或历史图片读取 |
| `--g1-mock-vision described --g1-mock-transfers compose` | 4 | 4 | 增加通用的 `act` 组合路径 |
| 普通默认配置 | 17 | 18 | 包括观察、预检、抓放等工具，API 另提供 `read_image` |
| 原生相机打开 `--g1-rgbd` | 21 | 22 | 增加取图、搜索、测量、复测四个入口 |

工具可见性和执行权限分开检查。后两行是通过本地测试模型核对的声明数量，不需要连接机器人。若用户只想知道两物体距离，原生会话可以直接测量并结束，无需调用搬放工具。

[模拟技能](../src/gpt_g1/agent_skill.py)接收一次完整的抓放请求。它在同一个本地执行线程中检查接近、抓持、移动、支撑、释放、撤回及可选复位。夹空或抓持丢失时会中止后续动作，模型无需在夹住物体时逐条发指令。[运行时](../src/gpt_g1/agent_runtime.py)会为原生 G1 选择[单独的技能引擎](../src/gpt_g1/g1_skill.py)。

在[一次中文三步任务](../runs/g1_visual_agent_20261213/strict_12041/three_00/described/g1_metrics.json)中，模型调用了三轮 `look → place_object`，最后调用一次 `finish`。共 7 次请求，模拟执行器完成 3 次搬放，每次 7 个阶段、9 条指令。更换物体优先复用角色、关系与测量。换一条路径可以用下面的 `act`。真实接触、力控、卡滞检测等物理能力仍需在相应后端单独实现和验证。

### 模拟桌面上的多步任务

在 Linux 或 WSL 的项目根目录运行。以下使用本机已有的两个解释器和本地兼容 OpenAI Chat 的模型服务，[实验记录](../runs/g1_visual_agent_20261213/RESULTS.md)列出服务启动参数。示例使用独立输出目录。

```bash
cd integrations/RPent
OPENAI_API_KEY=local-only NO_PROXY=127.0.0.1,localhost ~/ruag1-py312/bin/python -B -m rpent.cli.main \
  --robot g1 --planner api --model openai-chat:g1-qwen3vl-4b --base-url http://127.0.0.1:18746/v1 \
  --g1-python ~/ruag1-robot310/bin/python --g1-backend mock --g1-mock-vision described \
  --g1-mock-scene ../../docs/examples/visual_tabletop.json --g1-mock-transfers 2 \
  --g1-instruction "先把红色物体放进绿色盒子，再把黄色物体放进蓝色盒子。" \
  --max-turns 9 --max-tokens 400 --reasoning-effort none --planner-timeout-s 60 \
  --g1-image-budget 2 --output-dir "$(mktemp -d)"
```

1. `look` 返回带字母的图像、候选框、角色和本轮引用。引用由当前视图生成，不能拿上一轮的字母编号或原生测量的候选 ID 下发搬放。这里的搬放模式注册 `look`、`place_object` 和 `finish`，模型读不到场景文件和评分表。
2. `place_object(source_ref, target_ref, relation)` 执行一次搬放。可选 `inside`、`left_of`、`right_of`。左右采用俯视图方向，侧放以外沿间距 30 mm、同一横排为目标，模拟容差 2 mm。放入要求对象三轴尺寸均小于容器，中心已有物体时拒绝覆盖。该简化几何没有验证真实避障或接触。
3. 服务用新一对 RGB 和深度复核同一场景及注册轨迹。准备计划和执行之间仍会检查场景绑定。接近、抓持确认、搬运、支撑、松开、撤回及复位都由同一执行线程处理。松开后重新观察实际落点，核对几何关系、未选物体不变和空夹爪。途中丢失抓持或目标移动会停止后续动作。
4. `--g1-mock-transfers` 可给定 1–4 步，默认 1。每步通过验证后才更新 `completed_transfers` 和 `remaining_transfers`。提前结束多步任务会收到 `unfinished_sequence`。下一步要用新图重新选。可选 `--g1-mock-refresh` 在尚有下一步或遇到 `stale_scene` 时随工具结果附上新图和新引用。它不会自动重放失败的动作。

若要考察模型能否自行判断有几步，把上面命令中的 `--g1-mock-transfers 2` 换成 `--g1-mock-transfers auto`。仍然只给模型三个入口。此时搬放的第三个参数改为 `relations`，模型需根据指令申报全部 1–4 个关系。示例的两次调用均应传 `["inside", "inside"]`，每次只执行一个关系，用新图选择当步的物体和容器。第一份通过预检的序列会锁定，之后改动会返回 `changed_plan`。执行中途失败时停止。

在 `g1_metrics.json` 中，`declared_relations` 记录模型申报的顺序。完成自报计划仍可能漏掉用户要求的一步。用 `--suite planning` 比较明确步数与自主申报时，每个任务都给 10 轮预算。评分分别核对申报顺序、实际物体与目标、每一步的模拟状态、是否按协议结束。详见[实验记录](../runs/g1_visual_agent_20261213/RESULTS.md)与[逐次数据](../runs/g1_visual_agent_20261213/trial_index.csv)。

非交互 API 评测可以显式加 `--g1-mock-initial-view`。它在首个请求前调用一次只读 `look`，将实测图像和本轮引用直接附在任务消息中。预取记录在 `messages[0].initial_observation` 和实际工具记录里，不会虚构一次模型回复。比较时用 `toolkit_to_first_pick_call_ms` 和 `wall_ms` 纳入取图成本。它与中途附图开关相互独立，两个开关都默认关闭。

| 观察模式 | 模型获得的证据 |
|---|---|
| `image` | 合成 RGB、角色、候选框和引用。候选生成仍使用模拟器的配准及追踪信息 |
| `rgbd` | 另给出光学系可见表面中位位置和横纵跨度，单位 mm |
| `ranked` | 提供可抓物之间的远近、宽窄和左右比较，用于代替逐项读数和排序 |
| `described` | 在比较结果上加入像素颜色提示和有歧义时可选的物体及容器引用 |

同角色的相近颜色或同名颜色需要进一步区分。只有用户给出了明确空间限定时才传入 `--g1-mock-source-order` 或 `--g1-mock-target-order`，例如 `leftmost`。服务在相似候选内重新验证，没有唯一解时应停止并请求补充信息。参数不会从自由文本自动提取，不能用隐藏答案替代。两个选项在纯图像模式下不可用。

在 `described` 模式下，出现相近颜色时查看 `selection`。`source_refs` 列出可选的抓取对象，`inside_refs` 列出放入目标，`landmark_refs` 列出可作侧放参照的物体或容器。画面字母仅用于识图，`ref=null` 不能用于搬放。模型仍需核对用户要求的角色和颜色。两只同色盒子无法区分时，若用户只要求把物块放在另一物块左侧，可继续使用两个明确的物块引用。请求澄清通过 `finish(status="stuck", summary=...)` 返回，当前批处理会话在此结束。

`described` 首次按图中位置分配字母。当角色和颜色提示的组合能区分各个物体，后续视图沿用同一字母，每次给出新的完整引用。相同组合按当前画面从左到右排列，不能据此推断身份。场景注册依赖理想针孔相机、已知色板、角色及模拟轨迹，通过可见连通域、深度、位置和投影框的一致性建立引用。遮挡、候选合并或视野不完整可导致拒绝。该路径仅在视觉模拟下启用。

### 组合相对运动和搬放

如果只需要有序搬放，又不希望把总步数告诉模型，传 `--g1-mock-transfers stepwise`。模型每次选择当前关系，结束时记录 `concluded_transfers`。上限为 4 次，执行器不知道自然语言要求几次。提前结束仍可能被独立目标判为漏步。`--g1-mock-initial-view` 让首次请求直接拿到只读观察，`--g1-mock-refresh` 在执行之后或旧图被拒绝时返回新图。旧版本引用失效。可分辨的颜色与角色沿用画面字母，同色歧义仍需消解。

如果有路径要求，使用 `compose`。以下从项目根目录运行，模型服务和解释器沿用上节设置。任务文本没有实体 ID、步数或工具调用顺序。

```bash
cd integrations/RPent
OUT="$(mktemp -d)"
OPENAI_API_KEY=local-only NO_PROXY=127.0.0.1,localhost ~/ruag1-py312/bin/python -B -m rpent.cli.main \
  --robot g1 --planner api --model openai-chat:g1-qwen3vl-4b --base-url http://127.0.0.1:18746/v1 \
  --g1-python ~/ruag1-robot310/bin/python --g1-backend mock --g1-mock-vision described \
  --g1-mock-scene ../../docs/examples/visual_motion.json --g1-mock-transfers compose \
  --g1-mock-initial-view --g1-mock-refresh --g1-image-budget 2 \
  --g1-instruction "先将橙色滑块沿导轨向右平移60毫米，松开。然后把紫色物块放入蓝色盒子。" \
  --max-turns 9 --max-tokens 400 --reasoning-effort none --planner-timeout-s 60 --output-dir "$OUT"
```

| 需要表达的动作 | 模型传给 `act` 的 `path` 示例 |
|---|---|
| 向右平移 | `[{"direction":"right","distance_mm":60}]` |
| 抓一次，抬高、左移、降回原高度 | `[{"direction":"lift","distance_mm":70},{"direction":"left","distance_mm":90},{"direction":"lower","distance_mm":70}]` |
| 只改变横坐标，与本帧另一个表面对齐 | `[{"align":"x","target_ref":"C1"}]` |
| 一次抓取内先平移再对齐 | `[{"direction":"image_up","distance_mm":35},{"align":"x","target_ref":"C1"}]` |

`source_ref` 必须来自最近一次观测，表中的示例引用需换成本帧引用。模型可一次给出 1–8 段，每段 1–300 毫米。`right/left` 对应基座坐标 x 的正负方向，`image_up/image_down` 对应 y 的正负方向，`lift/lower` 对应 z 的正负方向。高度不能低于起点或高出 300 毫米，释放时须回到原支撑高度。对齐取同一帧重新确认的表面中位点，并扣除之前各段在该轴上的累计位移。它只用于已注册的合成桌面。表面点不能充当真机抓取位姿。

[场景文件](examples/visual_motion.json)可为可抓物加 `guide`。轴为 `x` 或 `y`，`limits_m` 是该物体中心在基座坐标系中的绝对行程。模型看到的 `guide_max_mm` 来自场景注册信息，每次更新为从当前位置出发各个方向的可用行程。它没有从图像推断关节，也没有给模型正确的目标行程。

非交互 `compose` 的判断分三层。

1. **任务与画面。** 仅使用指令和画面公开的颜色提示、角色及行程。明确提到的颜色或角色在画面中没有匹配时，`constraint_conflict` 给出原因，提交其他有效引用也会被拦截。单一数值超过已知导轨双向行程时有额外提示。动作能否执行仍按实际提交的逐段路径判断。词表和句式覆盖有限，尤其不能保证多物体指代和复杂条件正确。
2. **一次抓取。** 当识别出明确的单次抓取和多段要求时，`one_grasp` 给出最少的距离段数，以及是否需要对齐段。少报会在执行前返回 `incomplete_path`。可以使用本轮引用改正提议。这个检查无法保证方向、数值、次序或目标正确。多次抓取仍由模型逐步决定。
3. **三维复核。** `surface_base_mm` 来自标定投影后的可见表面。先按测量计算对齐位移，再用模拟器注册中心独立复核，误差超过 2 毫米时拒绝。不会用真值改写路径。抓持途中和松手后复查物体与参照物的轴向误差。如果下一段主动离开这一轴的位置，之前的对齐只在离开前有效。原始事件保留对应的步骤、参照 ID 和实测误差。

执行前复核颜色、角色、RGB-D、绑定与可用空间。逐段检查运动物体的轴对齐包围盒沿整条线段是否碰到其他物体，禁止通过普通搬放绕开导轨。执行器在同一命令线程里完成接近、抓持、逐段运动、支撑复查、释放、撤回和复位。掉落或测量不符时停止，模型不可重放失败动作。这里没有建模手臂全身碰撞、摩擦、力矩或滑块阻力。

## 2. Agent 能怎样调用三维感知

在部署环境中，确认相机配置后可用 `bash scripts/g1.sh agent-serve --backend g1-readonly --rgbd` 启动只读 G1 服务。以下为 JSONL 请求示意。标记 `VIEW` 和 `CANDIDATE` 的位置需换成同一会话中实际返回的 ID。像素仅作示例。

```jsonl
{"id":1,"tool":"get_rgbd_view","arguments":{"camera":"head"}}
{"id":2,"tool":"find_object","arguments":{"frame_id":"VIEW","queries":[{"label":"source","point_px":[303,272]},{"label":"target","rgb":[50,150,235]}]}}
{"id":3,"tool":"measure_rgbd","arguments":{"frame_id":"VIEW","regions":[{"label":"source","box_px":[280,250,360,300]},{"label":"target","box_px":[610,350,780,460]}]}}
{"id":4,"tool":"refine_object","arguments":{"frame_id":"VIEW","candidate_ids":["CANDIDATE"]}}
```

已知两个角色的颜色时，一次调用即可返回图像、候选、可见表面和相对位置。

```jsonl
{"id":5,"tool":"get_rgbd_view","arguments":{"camera":"head","queries":[{"label":"source","rgb":[180,65,25]},{"label":"target","rgb":[20,150,210]}],"compare":true}}
```

`get_rgbd_view` 带查询时、`find_object`、`measure_rgbd`、`refine_object` 和可选 `segment_object` 均可加 `compare=true`。同帧至少两块有效且框不重叠的表面才能比较。过期、缺测、标签冲突或候选未唯一时，检查 `comparison.available` 与 `reason`。可比较时，`nearest_to_camera` 和 `farthest_from_camera` 用光学 z，`leftmost` 和 `rightmost` 用光学 x，`widest` 和 `narrowest` 用可见表面 x 方向的 P95–P5。相邻极值差小于 5 mm 时相应结果为 `null`。宽度描述可见部分，不保证完整外形。

颜色候选和掩码可返回 `color_hint`。它使用组件内采样像素的 RGB 中位数，至少 80% 的采样点各通道与中位数的最大差不超过 22 才尝试按色相、饱和度和明度给出粗略名称。混色、低置信度或色相边界附近可为空。光照和反光会影响结果。所有这些输出均保留 `for_motion=false`。

| 接口 | 输入与返回 |
|---|---|
| `get_rgbd_view` | `head`、`hand_left` 或 `hand_right`。返回原生尺寸 `size_px=[宽,高]`、帧 ID、帧龄和图像。JSONL 客户端按 `view_artifact` 读 PNG，RPent 直接附带图像，隐藏本地路径和配置哈希。可选 `queries` 与 `find_object` 相同。 |
| `find_object` | 同一帧查 1–4 个不同标签。每项在 `point_px=[u,v]`、`rgb=[R,G,B]`、`reference_id` 中选一项。可加 `box_px=[左,上,右,下)` 和每通道容差 `tolerance`，默认 35，范围 0–80。引用必须来自同相机更早的缓存帧。 |
| `measure_rgbd` | 对 1–8 个原图像素框逐个测量。顶层 `ok` 表示处理请求，仍需检查 `regions[].ok`。中心无效时可改框或改用掩码。 |
| `refine_object` | 用原帧 ID 和其中 1–4 个不同角色的候选 ID，取一张同相机新图并重新搜索。RGB 和深度源时间戳、接收时间均须推进。返回 `previous_frame_id`、新帧 ID、新图与复测结果。 |
| `segment_object` | RPent 可选工具。查询同一原图的 1–2 个文本或像素提示，使用每项得分最高的 SAM3 掩码。默认最低分 0.2。结果附加 `segmentation_score`。`measure_masks` 是适配器内部 RPC，模型无需传大掩码。 |

所有坐标基于原图。预览图缩放或补边后要先逆变换，框含左上边界、不含右下边界。服务按配置哈希、相机、分辨率、Z16、配准、单位和时序检查 RGB-D 对。内存保留最近 6 帧 RGB 和深度，每帧至多 64 个外观候选。重启或淘汰会使引用失效，需重新取图。原图保存在服务数据目录 `views/`，不随内存淘汰而删除。旧 `get_rgbd_frame` 仍用于完整归档。

### 读懂测量结果

- 框测量从中心有效深度开始，以 ±15 mm 深度差找四连通域，要求至少 20 像素且占框面积至少 15%。点选搜索同时使用种子颜色和深度。颜色搜索及掩码测量统计面积至少 20 像素的连通域，按面积最多返回 4 个，`count` 保留总数。有效深度至少覆盖一半区域，中位深度 ±15 mm 范围内需支持至少 20 像素、60% 的有效深度和区域总面积的 50%。
- 每个区域最多抽样 8192 点。`surface_median_m` 是逐轴中位数，`visible_span_p90_m` 是坐标轴上 P95−P5，`principal_span_p90_m` 是主轴上 P95−P5。主轴跨度比至少 1.5 时才返回 `long_axis_unit`，方向的正负无语义。点云使用彩色相机光学系，长度单位为米。原深度流的 `stream_depth_m` 按 `depth_value_frame` 解释。覆盖率不代表识别置信度。
- 恰好两个角色都为 `unique` 且框不重叠时，`relation.delta_xyz_m` 为第二个表面中位点减第一个，另有欧氏距离。`identity_verified=false`、`camera_to_robot_verified=false`、`for_motion=false`。所得是可见表面的相对量，不能当作物体完整尺寸、抓取位姿或基座系移动量。
- `receipt_age_s` 以本机较早接收的那幅图计算。返回时超出 0–350 ms 会标记 `stale`。这是接收时钟，无法证明相机曝光同步。旧帧可以复盘，需要当前状态时重新取图。模型推理、网络和控制排队还会使观测进一步变旧。

### 表面相对支撑平面的高度

对于倾斜桌面，“离相机更近”可能恰好选中较低的表面。在同帧批量查询中传 `support_box_px`，框需包含所有被测区域和足够多的周边平面。可以与 `compare=true` 一起使用。以下是示意坐标，实际坐标应来自当前原图。

```python
measure_rgbd(
    frame_id=view["frame_id"],
    regions=[{"label":"a","box_px":[92,80,134,119]}, {"label":"b","box_px":[180,80,218,126]}],
    support_box_px=[32,32,290,205],
    compare=True,
)
```

也可在 `get_rgbd_view` 中同时传 `queries` 与 `support_box_px`。算法扣除各物体框，要求剩余区域至少有 80 个有效深度像素，且有效率至少为 50%。仅在近正视、内点占比足够、投影落入内点凸包且帧足够新时返回结果。先检查 `support_plane.available`，再按 `label` 读取 `surfaces[].signed_distance_m`。法向指向相机，正值在平面的相机侧。结果使用彩色相机光学坐标，不依赖基座外参。它表示可见表面偏离所拟合平面的距离，不能证明接触、物体厚度或完整高度。[合成测试](../runs/g1_baseline_20261214/plane_final.json)含正视、倾斜、噪声和五类拒绝样例。

### 基座坐标系下的只读预览

设置 `compare=true` 后可检查 `base_link_preview.available`。一个唯一表面也可做坐标转换。多个表面必须来自同一帧、各自唯一且框不重叠。原始测量仍在彩色相机光学系。预览用取图时保存的相机位姿把各表面的可见中位点转换为 `base_link` 下的 `point_m`，主轴只旋转，不平移。两个表面时还会给出第二点减第一点的 `delta_xyz_m`。

至少两个表面满足上述条件时，`base_link_preview.vertical_order` 给出基座 Z 轴上的 `highest_surface` 和 `lowest_surface`。每一端都独立检查和下一候选之间的差。小于 5 毫米时，该端为 `null`，不能推断唯一选择。相机光轴上的远近、基座 Z 值和相对支撑面的距离是三个不同量。基座 Z 值不能直接解释成物体自身高度。

在 `compose` 模拟中，`look` 可把抓取候选的最高和最低顶面同时映射为当前帧的 `graspable_vertical_order`，比较时排除盒子底面。距极值不足 5 毫米的候选有多个时，对应引用为空。已知整条指令时，只有识别到高低比较、顶面或相关空间表达，模型才会收到这项额外排序。交互时保留两端信息。筛选只影响展示，原始接口仍提供有效的同帧坐标。语言覆盖有局限，模型仍需自行选择引用。可对照 [RGB 相同的高低首测](../runs/g1_baseline_20261214/paired.html)、[提供高低关系后的复测](../runs/g1_baseline_20261214/height.html)和[额外排序干扰普通搬放的案例](../runs/g1_baseline_20261214/always.html)。

若组合模式首帧已过期，最多自动重取一次，两次都过期则拒绝给出动作引用。`g1_metrics.json` 的 `visual_captures` 记录取图总量、内部重取、过期、失败、帧龄和耗时。工具内部的取图已经计入工具耗时。

原生后端先核对配置摘要、相机和设备序列号。预览还要求 URDF 匹配、设备标定通过、相机到机器人变换有验证记录，且仅选用一种位姿来源。固定外部相机使用固定变换，机载相机使用取图时推进中的手臂、头部和腰部反馈，通过正运动学和安装变换求出相机位姿。本项目把相关接收时间跨度限制在 50 ms 内，未验证曝光同步。帧龄超限会同时撤回关系、排序和基座预览。

当前随项目提供的三份原生相机配置都未标记通过设备验证，正常会返回 `unverified_camera_to_robot`。正向路径只验证了合成数据和注入反馈。预览始终为 `for_motion=false`，不生成抓取位姿，不解锁控制。逐次检查 `tool_samples[].base_link_status` 和 `pose_receipt_span_s`，按工具汇总见 `base_link_statuses`。

| 状态 | 下一步 |
|---|---|
| `unique` | 当前查询得到一个有效表面。检查是否过期、是否与任务角色一致。 |
| `ambiguous`、`not_found` | 出现多个候选或没有候选。缩小框、点选或重新观察，不能默认取最大区域。 |
| `no_metric_depth`、`unbounded` | 检查深度缺失、混合表面和背景泄漏。超过半幅且触及至少三条图像边界的区域视为无界。 |
| `review` | 缺少上一帧的尺寸依据、位移超过旧框对角线，或弱对比度下借助旧深度才分离出候选。需复核。 |
| `inconsistent` | 可见范围向量的模长比超出 0.5–2，暂缓沿用旧引用。 |
| `unknown_frame`、`unknown_candidate`、`nonadvancing_frame` | 这是请求错误码。前两者需重新获取引用，后者需等同相机两路数据真正更新。 |

### RPent 的开关

在 [RPent G1 适配器](../integrations/RPent/robots/g1/README.md) 中，原生相机后端显式加 `--g1-rgbd` 才会向模型注册 RGB-D 工具。`--g1-sam3-port PORT` 可选接入已运行的 `127.0.0.1` 服务。适配器只提交会话里的原生 PNG，校验返回掩码的尺寸，按原生网格测深。SAM3 的第一候选不保证场景里只有一个物体。当前只用替身验证协议与掩码路径，未测真实分割模型精度。

API 模式的 `--g1-image-budget N` 控制当前上下文中的工具图像，包含自动取图、带说明的视图和由 `read_image` 读取的附件。设为 1 时仅保留最近一张，设为 2 及以上时保留第一张和最近的若干张。被替换图像的位置保留文字提示，既有文字和工具结果仍受 RPent 原有的历史压缩规则管理。默认不加此上限，不能与 `--no-images` 同时使用。此开关不限制本地落盘，也不改写用户输入或服务端帧缓存。使用外部视觉模型时，图像可能发给所选服务商。

## 3. 评估一次决策花在哪里

每次 RPent G1 CLI 运行都会写出以下文件。各次评测建议使用独立输出目录，方便把图像、步骤、轨迹和汇总一一对应。

| 文件 | 内容 |
|---|---|
| `transcript_g1_task.json` | RPent 现有的模型消息、工具参数和文字反馈。共用输出目录时可能包含多次追加的记录。 |
| `g1_trace.json` | 当前会话的工具时间段、图像与文字大小、检索状态、规划 RPC 和执行摘要。 |
| `g1_metrics.json` | 最近一次运行的决策周期、工具和独立执行结果。用 `run_id` 校验关联，不沿用上一轮遗留的 trace。 |
| `metrics/g1_metrics_<run_id>.json` | 每次运行独立归档，供 `agent-evaluate-runs` 汇总。 |
| `exec_*.json`、`exec_*_evaluation.json` | 已导出的执行证据及原有 episode 评估。需要动作和反馈细节时按执行 ID 查看。 |

### 计时和统计口径

1. `model_requests` 记录 API 请求处理器开始到完整返回的耗时，包括流式传输和可能的网络时间。`api_cycles[].offered_tools` 是该轮 SDK 请求的函数和终止工具，`returned_tools` 是模型生成的工具名，`tools` 是按时间窗口观察到的 G1 实际调用。一次响应可能生成多个调用，参数校验、取消或提前结束都可能造成差异。旧报告未记录的菜单保持未知。汇总时按观察到的菜单分组。`tool_call_response_ms` 只统计成功返回且带工具调用的请求，`non_finish_response_ms` 还排除只含 `finish` 的响应。二者是最接近论文口径的本地测量。SDK 没有公开的请求级时间保持为空，不用工具间隔代替推理时间。
2. `cycle_ms` 从 API 请求开始到下一次请求前所关联的最后一个工具结束，没有工具时止于响应完成。`toolkit_to_first_request_ms` 包括首次准备工作，`first_request_to_pick_call_ms` 只到第一次进入 `run_pick_place` 或 `place_object`，可能随后被拒绝。`wall_ms` 采用 RPent 主循环时钟，包含会话建立及收尾，排除之前的服务初始化。`unattributed_ms` 是扣除模型和工具时间段并集后的余量，包括调度、清理、等待或缺测，不能当作某个模型的计算成本。
3. `tool_union_ms` 用时间区间并集处理并发。`planning_rpc`、`server_ms`、`segmentation_ms`、执行器排队和动作时间都可能嵌在工具调用内，不应再次相加。执行器的 `queue_ms`、`first_command_ms`、`executor_ms`、阶段和复核次数来自同一执行器事件时钟。没有导出终态的已入队任务记为 `unconfirmed`，不伪造执行时长。
4. `usage` 读规划器报告的 token 数。`tool_text_bytes` 按 RPent 序列化后的工具文字统计，`tool_image_bytes` 为工具产出的 PNG 总字节。`tool_images_in_context`、`tool_image_bytes_in_context` 和 `omitted_tool_images` 反映单次请求中随工具结果保留或省略的图像。字节数与计费 token 不可换算。缺少的字段保留为空。
5. `pick_place.calls` 是进入工具的次数，`executions` 是服务确认接纳的执行数。`executed_run_goal_pairs` 以每次运行中每个 `(object_id,target_id,relation)` 组合为分母，分别报告首次、任意一次、末次验证通过的数量，以及多次尝试和失败后恢复的数量。只在规划前被拦下的运行会进入总运行数和未执行计数。没有 trace 的运行独立计数。`verification_pending` 代表本地复核，不会增加模型轮数或执行次数。
6. `finish_status` 和 `assessment` 保留 Agent 自报，物体任务成功要求执行器给出已完成、任务验证通过和物体结果通过的联合证据。单个关节动作完成、视觉测量成功、夹爪稳定都不能充当放置成功。`simulation_only` 只说明模拟反馈满足条件。模型请求失败、预算耗尽、超时、工具错误码、感知拒绝和失败阶段均可分别查询。
7. 汇总先按 `run_id` 去重，同 ID 的不同内容会报错。按任务指令与场景配置文件内容的哈希、后端、验证范围、模型、推理档、轮数、超时、输出预算、交互模式、相机和图像设置、故障模式及 `--g1-eval-label` 分组。标签不改提示。物理布局和模型部署版本无法从指令哈希推断，应另用标签记录。P50 取中位数，P95 取排序后第 `ceil(0.95 × n)` 个样本，报告有效样本数。按原始请求和工具样本汇总，不平均各次运行的 P95。

### 单独验证 Agent 选对了没有

执行器验证的是实际提交给它的物体和容器。若 Agent 选错了可抓物体，放置仍可能通过验证。评估指定物体的单次抓放任务时，给 `agent-evaluate-runs` 加上 `--goal-file`。文件只由离线汇总器读取，模型、工具和执行器都不会收到这份标注。

使用 [双物体双容器的标注示例](../runs/harness_offline_20261212/selection_trials/goals.json)。每个 `scenario_key` 对应一对预期的 `object_id` 和 `target_id`。标注应提前根据任务和场景真值确定，不能从被测 Agent 的动作反推。评估器拒绝重复键和未覆盖的场景。相同任务与配置哈希若对应不同实际布局，需按布局分别评分。

- `runs_with_verified_final_task` 记录执行器终态通过的运行数，交互报告的“验证通过”也按该口径显示。未提供标注时，无法据此判断选择是否符合指令。
- `requested_goal.verified_runs` 要求所有已接纳抓放都符合指定的物体和容器，最后一次有执行器的完成、任务验证与物体结果证据。对错误实体实际执行过动作，后续改正也不计入通过。执行前被拒绝的尝试另计工具调用。
- `requested_goal.by_run` 按运行列出首次通过、重复执行后通过、选错物体、选错容器、两者都错、未执行或证据不足等结果。含其他直接动作的运行单列，不按单一抓放评分。缺少记录不计通过。
- `all_costs_per_verified_run` 为同组全部运行的请求数、耗时和 token 各自求和，再除以符合指定目标的运行数。没有通过或某项缺测时，该项留空。`verified_wall_ms` 只统计通过的运行。脚本化回放的 token 不用于成本估算。

视觉模拟还支持[有序任务与应当停下的标注](../runs/g1_visual_agent_20261213/strict_12041/goals.json)。多步目标使用 `sequence` 数组，每步给出 `object_id`、`target_id`、`relation`。评分要求顺序、数量、关系及每一步的验证证据一致。单步的 `verified_first` 指首次被执行器接纳的搬放通过，之前可能有被拦下的调用。

对 `{"action":"abstain"}`，`correct_abstention` 需要成功观察、没有提出或调用搬放、未超时或耗尽预算，且以 `stuck` 结束。这只说明主动停下，提问是否准确需要看对话文本。`blocked_ambiguous` 表示服务阻止了歧义选择，`attempted_action` 包括参数未通过校验的尝试。实际移动记为 `unexpected_action`。

运行[视觉任务评测](../scripts/benchmark_visual_agent.py)时，脚本还会核对输入指令、场景、模型预算、每轮工具菜单和中间物体位置。`passed_and_finished` 进一步要求任务按规定结束。复现实验所用模型、命令和分母见[第二阶段报告](../runs/g1_visual_agent_20261213/RESULTS.md)。

组合动作可以单独标注，也可在 `sequence` 中与搬放混排。将下例写在目标文件 `scenarios` 中对应的 `scenario_key` 下，目标文件只交给离线评分器。

```json
{"sequence":[
  {"object_id":"part_32","moves_mm":[[60,0,0]]},
  {"object_id":"part_57","target_id":"bin_18","relation":"inside"}
]}
```

`moves_mm` 是从上一个点开始的有符号相对位移。评分从实测起点逐段累加独立目标，与所有观测拐点和释放后位置比较，允许 2 毫米位置误差。相同终点的反向往返也会判错。执行记录里的 `motion_step` 包含请求位移、可行终点、测得位置和抓持状态，`motion_checked` 复核释放后的物体与邻居。报告分别统计 `motion` 与 `pick_place`，`first_request_to_action_ms` 同时覆盖两类动作的首次调用。每次 `act` 只占一次工具调用。

## 4. 复现实验

在项目根目录执行。G1 与 RPent 各用自己的解释器。下面以 Linux 虚拟环境为例，替换其中的解释器路径。决策脚本只访问本机临时回环服务，使用固定响应和 mock 子进程，不需要外部模型或真实摄像头。

```bash
G1_PYTHON="$PWD/.venv/bin/python"
RPENT_PYTHON=/path/to/rpent-venv/bin/python
PYTHONPATH=src:vendor/python "$G1_PYTHON" -m pytest -q tests/test_agent_roles.py tests/test_g1_measure.py tests/test_g1_rgbd.py tests/test_agent_evaluation.py tests/test_agent_runtime.py tests/test_agent_memory_and_cli.py
PYTHONPATH=src:vendor/python "$G1_PYTHON" scripts/benchmark_rgbd_tools.py --output runs/replay_rgbd.json
PYTHONPATH=src:vendor/python "$G1_PYTHON" scripts/benchmark_object_harness.py --trials 10 --seed 42 --output runs/replay_perception.json
PYTHONPATH=src:vendor/python "$G1_PYTHON" scripts/benchmark_role_binding.py --trials 20 --seed 42 --output runs/replay_roles.json
"$RPENT_PYTHON" scripts/benchmark_agent_decisions.py --executor-python "$G1_PYTHON" --trials 3 --output-dir runs/replay_decisions
"$RPENT_PYTHON" scripts/benchmark_agent_decisions.py --executor-python "$G1_PYTHON" --check-selection --trials 3 --output-dir runs/replay_selection
PYTHONPATH=src:vendor/python "$G1_PYTHON" -m gpt_g1 agent-evaluate-runs --reports runs/replay_decisions/*_0*/metrics --goal-file runs/replay_decisions/goals.json --output runs/replay_summary.json
"$G1_PYTHON" scripts/render_harness_report.py --decisions runs/replay_summary.json --roles runs/replay_roles.json --perception runs/replay_perception.json --tools runs/replay_rgbd.json --output runs/replay_report.html
```

决策脚本要求新的输出目录，省略 `--output-dir` 时自动产生随机目录。汇总器接受一个或多个单次运行目录、`metrics/` 目录或单份报告。原来的 `agent-evaluate` 仍负责执行 episode。渲染报告只要求 `--decisions` 与 `--output`，可单独比较已有任务。运行数据位于 `runs/`，未携带运行记录的源码副本需要重新生成。

### 本地 RGB-D 调用

WSL Ubuntu、G1 CPython 3.10.22、头相机配置、1280×800 合成图，两块均匀色面及两档深度。预热一次，交替顺序各 20 次。计时从本地 dispatch 到 JSON 编码结束，排除图像上传、真实曝光、模型和动作。JSON 字节受路径及数值位数影响。

| 调用 | JSON 字节中位数 | P50 ms | P95 ms |
|---|---:|---:|---:|
| `get_rgbd_frame`，原图、预览、深度和元数据存档 | 1779 | 41.39 | 47.71 |
| `get_rgbd_view`，原图与内存帧 | 507 | 20.92 | 25.42 |
| `measure_rgbd`，已缓存同帧的两个框 | 825 | 9.96 | 11.70 |
| 取图后单独调用 `find_object` | 1957 | 42.46 | 48.62 |
| `get_rgbd_view(queries=...)` | 1675 | 41.46 | 45.08 |

最后两行测量相同两块表面，每轮核对相对位置一致。合并调用主要省掉一次客户端往返，服务端仍要做分割和测量。前两行的落盘工作不同，不能直接比作相同任务的速度。详见 [本地调用报告](../runs/harness_offline_20261212/rgbd_tools.json)。

### 目标变化回放

[合成回放报告](../runs/harness_offline_20261212/perception.json)包含 11 个条件，每个条件 10 次，种子 42。初始帧用正确种子点，比较在同一新帧沿用旧框与按外观重新定位。评分把 `unique` 作为接受，其余状态作为暂不接受。与已知中心的欧氏误差 ≤5 mm 仅用于本合成测试。参考值和测量复用同一反投影模型，因此这个实验不验证真实相机标定。

| 新帧条件 | 沿用旧框，10 次 | 复测，10 次 |
|---|---|---|
| 静止 | 10 次误差 ≤5 mm | 10 次误差 ≤5 mm |
| 小幅平移 | 10 次误差 >5 mm | 10 次误差 ≤5 mm |
| 大幅平移 | 10 次误差 >5 mm | 10 次 `review`，原始候选都在 5 mm 内 |
| 中心深度空洞 | 10 次无结果 | 10 次误差 ≤5 mm |
| 新增同色干扰物 | 旧目标没动，10 次仍正确 | 10 次 `ambiguous`，牺牲覆盖率以保留歧义 |
| 缺少深度 | 10 次无结果 | 10 次 `no_metric_depth` |
| 移除物体 | 10 次返回背景表面 | 10 次 `not_found` |
| 换成更小的同色物体 | 10 次误返 | 10 次 `inconsistent` |
| 异地换成同外观物体 | 10 次误返 | 10 次 `review` |
| 低色差并移动 | 10 次误差 >5 mm | 10 次 `review`，原始候选都在 5 mm 内 |
| 原地换成同颜色同形状物体 | 10 次无法察觉替换 | 10 次仍返回 `unique`，无法确认身份 |

最后一项说明外观连续不能保证实例连续。在需要确认原物体的任务中，必须另有能辨别身份的证据。

### 物体与任务解耦

[角色绑定回放](../runs/harness_offline_20261212/role_binding.json)使用固定示例 ID 与当前角色策略分别处理相同场景，种子 42。每组 20 个随机布局，改变位置、尺寸、实体顺序和名称。每次都检查实际落点、其余实体位置以及拒绝时命令数。两套策略共 280 次运行。

| 条件 | 固定示例 ID | 角色策略 |
|---|---|---|
| 原名称、不同布局 | 20/20 通过 | 20/20 通过 |
| 两个实体均改为随机 ID | 0/20 通过 | 20/20 通过 |
| 两个物体并显式选定其中一个 | 0/20 通过 | 20/20 通过 |
| 多物体未指定、多容器未指定、缺容器、物体过大 | 每组 20/20 拒绝 | 每组 20/20 拒绝 |

这里的角色由模拟场景提供，比较的是名称依赖和绑定逻辑。该结果无法证明视觉模型能辨认新类别，也无法证明新物体在真机上能被抓牢。

### RPent 决策与执行路径

[逐组指标](../runs/harness_offline_20261212/decision_trials/comparison.json)来自 RPent Python 3.12、G1 Python 3.10 的两个进程及脚本化回环模型。每组 3 次，交替正序与逆序，最大 4 轮、30 秒预算、关闭图像。共 21 次运行，57 次 API 请求，18 次模拟抓放被接纳。每个请求的工具名由脚本预设。服务返回的 token 数是测试占位值，不能用来估算真实模型成本。

| 条件 | 每次请求轮数 | 抓放调用 / 已接纳执行 | 已验证运行 | 工具文字中位字节 | 首次请求到抓放调用 P50 ms | 整次运行 P50 ms |
|---|---:|---:|---:|---:|---:|---:|
| 先读完整场景 | 3 | 3 / 3 | 3 / 3 | 3683 | 43.62 | 3269.79 |
| 先查注册角色 | 3 | 3 / 3 | 3 / 3 | 2803 | 40.59 | 3358.05 |
| 唯一角色直接绑定 | 2 | 3 / 3 | 3 / 3 | 2566 | 28.13 | 3397.73 |
| 未注册目标 | 3 | 3 / 0 | 0 / 3 | 1698 | 41.79 | 2507.44 |
| 选错后改正 | 4 | 6 / 3 | 3 / 3 | 4023 | 44.60 | 3417.28 |
| 模拟夹空 | 2 | 3 / 3 | 0 / 3 | 2599 | 28.91 | 3006.96 |
| 模拟抓持反馈迟到 | 2 | 3 / 3 | 3 / 3 | 2567 | 29.39 | 3310.81 |

单次场景查询文字从 1116 字节中位数降到 236 字节，减少约 79%。唯一角色直接绑定又省掉一次请求。整次运行时间未同步下降，样本数也不足以判断真实延迟的差异。故障组用于检查拒绝与恢复，不能混成一个任务成功率。

夹空组在 `close_and_verify` 中止，3 条模拟命令后未进入搬运。延迟反馈组每次本地复核一次，仍只用 2 轮。选错后改正属于执行前重新选择，3 次都是首次获准的执行通过。可通过 `--g1-mock-fault grasp_miss` 或 `--g1-mock-fault delayed_grasp_evidence` 重现相应 mock 条件，原生后端拒绝这两个选项。

### 选错物体或容器时会发生什么

另用[两个物体和两个容器](../runs/harness_offline_20261212/selection_trials/selection_scene.json)做了 12 次对照。指令要求把 `base_link` 下 x 坐标最大的可抓物体放进 x 坐标最小的容器。脚本根据场景安排一次正确选择和三种误选，各重复 3 次。所有组合在模拟中都能放下。

| 脚本指定的选择 | 执行器验证通过 | 符合指定任务 |
|---|---:|---:|
| 两个角色均选对 | 3/3 | 3/3 |
| 物体选错 | 3/3 | 0/3 |
| 容器选错 | 3/3 | 0/3 |
| 两者都错 | 3/3 | 0/3 |

[逐次选择评分](../runs/harness_offline_20261212/selection_trials/comparison.json)识别了全部 9 次故意误选。这项对照只验证评分逻辑。另见[原 21 次决策回放的目标复核](../runs/harness_offline_20261212/decision_trials/goal_evaluation.json)。两项实验分开统计。

### 真实录制帧和真机的后续验收

先在相同录制帧和任务集合中交替比较完整观测、角色查询、批量测量、跨帧复测和图像预算。固定模型版本、提示、布局、解码参数、最大轮数及重试预算。按物体类别与场景划分留出集，单独报告误选、拒绝、过期、每次任务 token、决策延迟 P50/P95 和零执行运行。用独立标注或外部测量确定几何误差，不能复用被测反投影当真值。

真机单列首试成功数 / 任务总数、限定重试后的成功数 / 任务总数、介入次数、失败耗时和独立放置证据。几何误差预算应由实际抓取余量扣除标定、轨迹跟踪和控制误差确定。5 mm 的合成评分门槛与 15 mm 的分割窗口均不是运动许可。
