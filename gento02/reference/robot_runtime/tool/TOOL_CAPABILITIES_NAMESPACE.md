# Tool 能力声明与 namespace 交付（2026-10-31）

本批接续前三项收尾，完成剩余两项代码改造。Tool 分支仍为 `feat/guiguo1031/tool-config-decoupling`，默认构建版本为 `1.1.7.92`。
Core 与 Tool 需要使用本批源码配套构建。前端沿用前三项已适配的通用配置界面，无新增驱动类型判断。

## 能力归属和消费

Tool 发布已应用配置对应的公共上下文，实际位置为部署用户的 `~/.tj_config/apex-tool/generated/current/runtime.env`。宿主保留 `/etc/apex/tool` 兼容链接；配套 Core 的 Backend/Teleop 容器将 `generated/` 只读挂载到 `/run/apex-tool-config`，使用 `APEX_TOOL_RUNTIME_FILE=/run/apex-tool-config/current/runtime.env`：

```text
APEX_TOOL_CONTEXT_VERSION=1
APEX_TOOL_TYPE=wuji
APEX_TOOL_CONFIG_REVISION=2
APEX_TOOL_REQUIRES_GLOVE=1
```

- Tool 定义当前驱动是否要求现有手套输入流程；类型与能力的映射只存在于 Tool。
- Core 的 shell launcher 和 launch 文件统一调用 `tool_glove_mode()`，不再包含 Wuji 等工具名称判断。
- 保留原有选择规则：用户显式选择 dexhand、APEX_GLOVE_MODE=true，或 Tool 声明 requires_glove 时启用手套模式。
- 未发现 Tool 公共上下文时，能力默认为 false；用户显式输入选择仍可使用。
- 已有上下文缺少能力字段、版本未知或值非法时，Teleop HTTP start/restart 返回 409。进程 guard 也会在创建 ROS 节点之前拒绝，避免 CLI 跳过 API 校验。
- runtime 接口增加 `context_version` 和 `capabilities.teleop.requires_glove`，取 applied 配置；保存候选不会改变该结果。
- 安装升级会补齐旧 applied/candidate 版本的派生上下文字段，不覆盖客户参数、不改变 revision、不启动驱动。应用和回滚继续使用已有原子 current 链接与生命周期互斥。

本批保留当前行为：Wuji/WujiHand 声明 requires_glove=true；其余现有类型为 false。
Wuji2 有自己的输入和模式接口，本批不擅自将其接入 Wuji 一代手套流程。
该能力仅描述当前 Core 已有的 glove_mode 决策，不承诺任意工具控制协议可自动兼容。

Core schema v3、Tool 配置 schema v1 和公共上下文协议 v1 是三个不同版本。

## Namespace 改动

| 路径 | 行为 |
| --- | --- |
| Wuji2 | 去除固定 TOPIC_NS=/tj；手部状态、命令、模式、使能服务和触觉话题跟随 APEX_ROS_NAMESPACE，节点也使用同一 namespace |
| Wuji 一代 launch | 读取实际参数文件，传入节点 namespace 和脚踏/回放键/回零状态话题覆盖值 |
| Wuji 一代 C++ 默认参数 | 按节点 namespace 构造 Apex 控制话题；保留无 namespace 手工启动时默认 tj 的兼容行为 |
| Wuji 一代出厂 YAML | 三个 Apex 控制话题改为相对名称 |
| XHAND、ZY 原生 launch | 使用公共 namespace 校验；XHAND 的旧参数选择器继续兼容并按所选 namespace 绑定 |
| Tool Runtime | 从 Core 已应用 runtime 读取并校验 namespace，明确传入容器，忽略旧 apex.env 的过期值 |
| DM / ZY | 沿用已支持的 namespace 传递和相对命令/反馈话题，未更改电机控制逻辑 |

新公共命名辅助函数位于 Tool 的 `apex_tool/ros_names.py`。
默认 `tj` 的话题名称保持原样；例如配置 `robot_a` 后，Wuji2 使用 `/robot_a/control/footkey2`、`/robot_a/hand_left2/joint_states` 等。
内部已带当前 namespace 的名称不会再被重复加前缀。

## 兼容范围和风险

1. Wuji 一代 `/hand_left/...`、`/hand_right/...` 仍为全局接口。现有 Core 的录制允许列表和 gento_replay 正在使用这些路径，源码已逐项核对，本批不修改它们。
   因此不能宣称仅更改 namespace 就能彻底隔离多台 Wuji 一代设备；共用 ROS Domain 的多机环境仍需单独规划全局接口。
2. 旧参数中恰为 `/tj/control/footkey`、`/tj/playback_key`、`/tj/info/go_home_status` 的三个默认路径，会跟随系统 namespace。
   其他显式绝对路径按客户配置保留。若现场刻意跨 namespace 使用上述旧默认路径，升级前需人工核对；不会批量替换 YAML 或录像内容中的 `/tj`。
3. 修改 namespace 后，外部控制端和录像回放目标必须使用同一名称。历史录像不会自动重写，不能在未核对目标的情况下直接回放到设备。
4. Wuji 一代受管节点的名称现在位于所选 namespace 内；按固定根节点名监控的外部工具需同步核对。手部全局话题和服务名称保持兼容。
5. 公共 Runtime、Core overlay、ROS/DDS、部署账户依赖继续保留。此改造未将 Tool 变成独立宿主 ROS 服务，也未修改 SDK 的使能与运动策略。

## 打包与升级

沿用 `Apex_Tools/debian/build_arm64_deb.sh`，默认版本 `1.1.7.92`，必须重新构建 native overlay，不能复用整合发布前的 install/stage。
私有 SDK、Wuji2 wheel、ARM64/Humble 版本及校验要求不变；无需为这两项改造重建 Common Runtime Image。

1. 先停止 Teleop 和 Tool，再安装本批 Core、Tool。升级期间不要手动启动 Teleop。
2. Tool postinst 补齐能力字段，但不启动驱动。Core 更新后遇到旧能力文件会拒绝启动 Teleop，这是预期兼容保护。
3. 核对 current/runtime.env 的 context version、applied revision 和 glove 标志。
4. 核对 ROS namespace、三个 Wuji 控制话题的现场配置，以及使用全局 /hand_* 的外部消费者。
5. 先启动 Tool、核对反馈，再手动启动 Teleop。改变 namespace 后，在受控条件下验证控制、状态和录制/回放目标。

## 能力与 namespace 阶段验证记录

以下为整合发布前的历史记录；本次发布验证见 [RELEASE_1.1.7.92.md](RELEASE_1.1.7.92.md)。

本轮结果：

- Core Backend：493 passed、8 skipped。
- Tool Python/launch/配置/包合同：302 passed、30 skipped。
- Core 打包回归：237 passed、26 skipped。
- 私有 SDK 包内容与历史 fixture 等环境跳过项沿用前批条件，不作为实机通过依据。
- 前端代码未在本轮修改，沿用前三项已通过类型检查与生产构建的版本。

测试覆盖：

- Core 对未来工具名称按能力选择，而非按名称猜测。
- 显式手套输入、缺失/未知能力协议、HTTP 拒绝和进程 guard 的早期拒绝。
- 真实 Tool 生成的 applied 公共文件被真实 Core 消费；候选保存不改变结果，应用与回滚正确切换。
- 旧公共上下文升级保留 applied/candidate 版本和客户配置字节。
- 默认 tj、自定义 robot_a、非法 namespace 和不重复加前缀。
- 实际 Wuji launch 传入的 namespace、旧默认话题转换和自定义绝对话题保留。
- 实际 Wuji2 构造函数注册的发布、订阅和服务均使用所选 namespace，并且构造过程不使能或发送电机命令。

Python/launch 测试使用模拟 SDK，不连接真实设备。
本批修改了 Wuji 一代 C++ 默认参数，但未具备私有 SDK 条件进行完整 ARM64 编译；相关测试跳过必须保留记录，正式 Deb 安装和实机验收仍由打包测试阶段完成。
