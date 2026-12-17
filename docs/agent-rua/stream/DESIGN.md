# 从 Skydive、Fast-RUA 和 PyRUA 到本机可检验的问题

2026-12-16。研究目标仍是让 Agent 在新物体、新指令和执行中变化的环境中组合共享能力，凭新观测纠错，最终验证整条指令。原问题、之前的误判与外部评测的范围见[交接说明](../HANDOFF_5090.md)。

## 演示里有哪些可以直接验证的事实

[OpenAI 对 Skydive 的说明](https://openai.com/index/meet-skydive/)描述了输入桌面视频和用户语音、执行中继续观察并接受插话的交互方式。网页效率、某段录像的播放速度、界面显示帧率、控制延迟和物理任务成功率是不同的量。公开的计算机使用提速没有提供这台 5090 上的机器人响应时延。

- [skydive2robot 控制台原片](https://github.com/Hooraydaydayup/skydive2robot/blob/main/demo/fde08fd15042002084321fff6d429459.mp4)长约 102 秒，无音轨。抽看全片并放大第 30 和 98 秒。第 30 秒右臂 Z− 高亮，中间是头部与两路腕部图像，底部有各臂位置和开度。第 98 秒为 ENDED。作者在[运行说明](https://github.com/Hooraydaydayup/skydive2robot)中写明该轮没有完成抓取，等待输入时仿真暂停。不能从视频估计语音到动作的时延。
- [SkyRUA](https://github.com/HexaFuture/SkyRUA)把相机、Python 输入和反馈放在同一页。[原片](https://github.com/HexaFuture/SkyRUA/blob/main/docs/skyrua_demo1.mp4)长 334.8 秒，作者的缩略展示为 20 倍速。第 233 秒左边显示夹持物滑脱，当前动作序列中止，右边的揭盖任务显示 388 步成功。第 333 秒左边排数任务显示 506 步、100 分。由此加入失手后的恢复测试。这里核对的是屏幕反馈，没有独立运行其评分器。
- [演示索引](https://github.com/LambdaHumanoid/Awesome-skydive-robotics)可继续追溯原始发布。两条 X 链接在这里无法直接核验完整原片，不推断训练条件、重试次数或总体成功率。没有将本地用户画面送到外部服务。

本机把界面与控制分开测。浏览器展示同步俯视、侧视、腕部、当前编码器、输入处理和模型耗时。人或桌面代理可点六轴与夹爪。自动测评直接调用同一组仿真执行器，不把基准分数称作鼠标操作分数。详见[使用方法](CONSOLE.md)。

## 27B 代表什么

| 来源 | 论文实际条件 | 本机借鉴 |
|---|---|---|
| [Fast-RUA 论文](https://arxiv.org/html/2612.06021v1)与[权重说明](https://huggingface.co/collections/Haodong082399/fast-rua) | Qwen3.8-27B，外置三维感知和执行，非思考模式简洁 SFT、通用视觉问答混合训练，再在 LIBERO 里在线强化学习。30 次强化学习更新约 650 GPU 小时。RoboLab-120 保留环境从基础模型 20.0% 到 SFT 42.1% 再到 RL 50.8%。论文中的 88.76% 来自 LIBERO 训练过程 | 把几何计算交给测量层，控制模型输出长度，分开统计开发、同任务新布局、跨环境迁移。RL 权重已经接触 LIBERO，在那里不能解释成全新任务零样本 |
| [PyRUA-Lean](https://github.com/DAGroup-PKU/PyRUA-Lean) | 早期 v0.1 使用 Qwen3.5-4B 和 GRPO。作者报告在 655 个训练未见实例上从 18.8% 提升到 44.1%，高于该实验未训练的 27B 基座 | 保留小模型、相同公开观测和动作预算。参数量不能代替适配与测量 |
| [PyRUA-Coder 1.0 论文](https://arxiv.org/html/2612.17172v1)与[消融](https://dagroup-pku.github.io/PyRUA-Lean/coder/) | Qwen3.8-27B，通过共享 Robot API 写 Python，命令旁保留少量未编码的上下文信息。冻结视觉编码器，在 LIBERO 和 RoboDojo 上蒸馏和 GRPO，共约 12,000 H100 等效 GPU 小时。约 0.91 秒对应单轮约 154 个 token、FP8、专门训练的 MTP 和 48 GB RTX 4090 | 让模型指定少数当前引用并保留已完成部分。显式区分工具提议、几何重检、动作、反馈和完成报告。用受限动作语法，模型输出不交给 Python 执行 |

Fast-RUA 在相同 SFT 数据下对比的 4B、9B、27B 分别为 18.3%、30.8%、42.1%。其中小模型为 Qwen3.5 系列。这里的对照是[原 Qwen3-VL-4B](https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct-GGUF)与[通用 Qwen3.8-27B](https://huggingface.co/Qwen/Qwen3.8-27B)的[本地 GGUF 量化版](https://huggingface.co/bartowski/Qwen3.8-27B-GGUF)。语言权重均为 Q4_K_M，视觉投影分别为 Q8_0 和 F16。架构、分词、投影和预训练同时变化，结论针对本机部署组合。这一组通用模型都没有在本项目做后训练，也未加载上述专项机器人权重。固定参数及哈希见[预登记](protocol.json)。

[PyRUA 项目 12 月 12 日发布说明](https://github.com/DAGroup-PKU/PyRUA-Lean)提供 1.0 的 API 和运行框架。公开链接中的 4B 权重属于较早的 Lean 系列。本机未把相机画面送入第三方 API。另设 [Fast-RUA 机器人策略](https://huggingface.co/Haodong082399/Fast-RUA-27B-RL)对照，保持通用 27B 的推理引擎、视觉投影格式、量化方式和受限动作接口。其 LIBERO 训练经历和原生动作接口差异应与结果一起报告。

## 流式实验到底改变了哪一层

[RUABench](https://github.com/RLinf/RUABench)区分离线暂停和按墙钟推进，20 Hz 控制与 200 Hz 物理积分。本项目自建的小环境用 MuJoCo 每 2 毫秒积分一次，20 Hz 获取并处理 RGB-D、接收指令和下发控制。各任务的外界变化在独立的夹具端生成，物体的抓取、搬运和掉落依靠接触。只有演示期的运动和指定干扰使用环境侧设置。机器人是带六轴位置执行器和平行夹爪的简化机构。没有移动底盘、双臂、关节逆解、真实遮挡噪声和触觉传感器。

- `live` 每个周期接收文字更新。后台单槽 VLM 同一时间只推理一次，图像环形缓冲只保留最近 13 帧。收到新指令先停止旧动作，版本号失效的回复记入日志，绝不下发前缀。已确认高位夹持时，只让模型选择新托盘或保持，避免重新抓取。
- `turn` 在动作段交界才采纳指令或位移。两组保留相同腕部检查和独立停止。`paused` 会在推理时冻结物理时钟并单列阻塞时间。外部语言到达时钟继续走。
- `last` 只看当前帧，`pair` 看相隔约 600 毫秒的两幅带标签图。`live` 额外给出公开 RGB-D 重建得到的每块表面二维位移。按观测颜色做唯一对应。标签由当前图中位置生成，不是跨帧物体编号。无唯一对应时不补答案。早期独立落稳导致细微画面差异，最终协议在发来指令前同步两条历史的物理状态。验证器逐对核对 RGB-D、标签图和单帧请求字节。
- `json` 与 `live` 使用同一信息和相同执行器，只改动作的生成格式与提示。两种格式都要等到完整响应才执行。`SSE` 测到首个非空文本和完整响应的时间，不能由此推论模型有持续输入的视频或语音通道。这里是异步相机、离散文本和同步的局部动作控制。模型按事件读取图像。没有加载 Skydive 或连接 Mac。
- 旧动作中断耗时从外部输入实际到达到控制器接受中断，另报到下一次有效下发。额外路径从首次采到事件的时刻算至中断，余动还包括本体稳定过程。模型时间从本地 HTTP 发送到完整回复，观测年龄从曝光开始到下发。两者都不包含模型冷启动。对照按相同任务子集计算，强制停止单列。

## 跨环境边界

[RoboDojo 官方](https://github.com/RoboDojo-Benchmark/RoboDojo)要求评测器、资产与 XPolicyLab 配套。参考[本仓 RPent 指南](../../../integrations/RPent/docs/source-zh/rst_source/simulators/robodojo.rst)核对，本机已有的 Isaac Sim 6.0.1 与 Isaac Lab 3.0.0 不等于指南中的 Python 3.11、Isaac Sim 5.1 和指定 Lab。官方数据集 [7289160](https://huggingface.co/datasets/RoboDojo-Benchmark/RoboDojo/tree/7289160159f99f9a65d3dc56921b053e14676326/Assets)列出的 Assets 约 41 GB，不包括另行取得的策略、分割模型和 NVIDIA 场景资源。现有 RPent 默认动作来自另一个策略，直接启动其示例无法衡量 Agent-RUA。经用户确认许可后，单独安装了 5.1。参考环境在 RTX 渲染初始化时崩溃，未产生任务成绩。已有的 Isaac 安装保持原样。使用其独立副本和[兼容适配](../dojo/COMPATIBILITY.md)后，RoboDojo 任务已能运行。成绩只按实际版本报告，未提交榜单。

[双臂仿真](../dojo/REPRODUCE.md)使用头部和双腕彩色图、关节与末端状态。模型一次选择带视觉标识的控件和操作顺序，局部控制每步读取状态，执行后重新定位。它检验共享工具能否在另一台模拟机器人上工作，未实现持续视频语言模型或中途语音打断。无任务名字、初态文件或真值坐标输入模型。调试观察、实拍记录和仿真动作回合的分母各自独立。

实际独立环境采用 [LIBERO 官方代码与原生初态](https://github.com/Lifelong-Robot-Learning/LIBERO/tree/8f1084e3132a39270c3a13ebe37270a43ece2a01)。[Panda 迁移](../transfer/RESULTS.md)用于检验真正在接触中搬的是哪一件，另用[自建流式环境](RESULTS.md)控制改口时间和运动历史。两者的控制成本、视角、难度和计分规则不同，不合并成功率。
