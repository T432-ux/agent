# 左臂面包抓放任务入口

## 当前场景规划入口

`gpt_g1.bread_scene_task` 将新位置试验中的区域定位、接触目标生成、路径检查、一次空夹恢复和实际状态复核接入同一常驻会话：

```bash
PYTHONPATH=src .venv-rpent/bin/python -u -m gpt_g1.bread_scene_task --run-dir runs/NEW_SCENE_RUN
```

初始检查点读取新图像后，提供本次面包区域、附近至少两个桌面点，以及盒内底面和盒沿点。例如命令结构如下，坐标必须按当前图像选择：

```json
{"tool":"approach","visual_ok":true,"bread_roi":[135,420,275,545],"table_uv":[[203,550],[280,500]],"box_uv":[474,307],"rim_uv":[473,242]}
```

默认使用原始 RGB/深度像素；缩小预览图的坐标需指定 `"pixel_space":"view"`。后续依次在 `precontact`、`grasp`、`held`、`placed`、`final` 检查点查看图像，发送带 `visual_ok:true` 的 `descend`、`grasp`、`place`、`return`、`finish`。这些命令每次只能在实际审核对应新图像后发送。

首次夹紧后进行一次 60 毫米试抬。若 `held` 明确观察到空夹，可发送 `{"tool":"retry","visual_ok":false}`；入口抬高、张开、另存深度并进入 `retry_initial`，随后用新的 ROI 重新发送 `approach`。该分支最多一次。执行结果不明或失败会锁定为 `fault`，不会自动重试。

路径生成会分别检查连续混合轨迹和在中间路点停稳的轨迹，选择通过采样检查且耗时较短的一种。多个有限动作仍在同一执行批次中自动完成，模型不在每个路点介入；停稳方案不承诺无停顿通过路点。原有速度、加速度、jerk 与控制器检查保持不变。

该入口使用 agent 审核的颜色区域和经验几何，尚未接入自动局部视觉伺服；相机、RGB-D 配准和夹指接触偏移仍不是经独立验证的硬件标定。路径检查仅是经验包络采样。盒子位置和头腰参考仍受检查，不能将此入口视为任意物体、任意桌面环境的通用抓取器。每轮完整结果、动作间隔和 `checkpoint.json` 保存在新目录；可用 `--task-start-unix` 记录优化工作开始时钟，使优化耗时与实机运行耗时同时可见。

面包可以相对历史位置大幅移动，每轮按当前 RGB-D 生成目标并求解关节路径。2026-11-02 已取消约 82.5 厘米的中心距离拦截；URDF 连杆长度与经验夹持偏移的计算仍保存到 `reachability.json`，标记 `diagnostic_only=true`，不参与规划放行或拒绝。目标是否能形成候选，由实际逆解和路径检查决定；候选搜索失败也不等于已证明硬件物理不可达。

当前朝向候选仍只绕基座竖直轴旋转，保留原抓取方向的竖直分量，尚未自动搜索大倾角、偏心边缘抓取或腰部调整。取消位置门槛使随机位置进入重新规划，不代表所有位置都已有可执行抓取方案。

离线检查：

```bash
PYTHONPATH=src:tests:vendor/python PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION=python .venv/bin/python -m unittest test_bread_scene test_bread_task test_g1_direct_control test_agent_trajectory -q
```

## 原有单点定位入口

入口：`src/gpt_g1/bread_task.py`。从工作区根目录执行：

```bash
PYTHONPATH=src .venv-rpent/bin/python -u -m gpt_g1.bread_task --run-dir runs/NEW_RUN
```

必须使用新的运行目录。启动阶段只采集状态和图像；头部深度采集与控制服务启动重叠进行。每个检查点只输出简短状态和图像文件路径，完整反馈保存在运行目录中。

观察当前现场、检查头部图像后，选择面包顶面中心和盒内底面像素，再发送 JSONL 命令：

```json
{"tool":"approach","visual_ok":true,"bread_uv":[346,486],"box_uv":[474,307]}
{"tool":"grasp","visual_ok":true}
{"tool":"place","visual_ok":true}
{"tool":"return","visual_ok":true}
{"tool":"finish","visual_ok":true}
```

这里的像素只是上轮示例，每轮必须从新图像选择。默认使用原始深度图像坐标；若直接在缩小后的PNG上选点，加入 `"pixel_space":"view"`，入口会换算到深度图坐标。以上五行也不是可直接整批提交的执行脚本：每行均须等待对应检查点、检查新图像后单独发送。依次确认夹指包住面包两侧、试抬后面包随夹爪抬起、面包已释放在盒内，以及返回后面包仍在盒内。`visual_ok` 表示助手或操作者实际完成视觉核验，不能由夹爪状态码代替。

如果 `held` 检查点确认首次空夹，可发送 `{"tool":"retry","visual_ok":false}`。入口在同一控制会话内抬高25毫米、张开夹爪，采集新的RGB和深度并停在 `retry_scene`。检查新图像后，发送 `{"tool":"retry_approach","visual_ok":true,"bread_uv":[307,503],"extra_depth_m":0.008}`；像素必须按本次图像重新选择。额外下降量只允许0–10毫米；该参数控制主动追加的接触深度，不限制面包位置变化。重试目标重新求逆解，并采样检查对齐、下降时经验接触点相对桌面的高度及搬运时的盒沿净空。随后依次检查 `retry_grasp` 和 `retry_held`，发送 `grasp` 和 `place`。只允许一次此类纠偏，不会无限重试。

该恢复分支依据本次实际成功的纠偏动作接入，集成方式经过离线回放验证；本次现场纠偏使用的是先前控制入口，新的集成恢复分支尚未重新做整流程实机试验。

入口在第一次运动前一次生成四批路径，使用原有插值、速度/加速度/jerk 限制及底层故障和反馈检查。参考数据来自 `runs/left_bread_green_box_20261029` 的成功实机记录。2026-11-02 已移除面包相对历史位置的 10 厘米距离门槛和 1.2 厘米高度差门槛，以及重试时的 8 厘米横向门槛和固定抓取高度区间；新位置重新生成抓取目标并求逆解，下降路径采样检查经验接触点与桌面的净空。

该单点入口仍复用历史抓取方向和搬运/返回路点，并检查头腰参考、初始手臂及盒子位置。桌面高度沿用参考场景，几何包络和盒沿采样不是通用碰撞规划器。随机摆放实验优先使用上面的当前场景入口，以新 ROI 和附近桌面点重新生成接近、搬运及返回路径。

命令顺序不符、缺少视觉核验或重复执行会被拒绝。动作结果不明或失败时停止自动续跑；`close` 关闭会话，不自动复位或重新发令。最近的阶段和图像路径保存在 `checkpoint.json`，上下文交接优先读取该文件。

正常结束会生成 `task_result.json`，记录启动到复位、初始状态到复位、执行器占用和动作间隔。优化与测试时间应另记，不算作实机执行成绩，也不能从用户总等待时间中隐去。

离线验证命令（无硬件连接）：

```bash
PYTHONPATH=src:tests:vendor/python PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION=python .venv/bin/python -m unittest test_bread_task test_g1_direct_control -q
```

执行前可将复盘结果整理为短交接记录，避免在运行途中读回大量历史日志。此入口不修改 Codex 的上下文设置，也不保证平台不会自动压缩上下文。

2026-10-29 的[新位置试验记录](../runs/left_bread_green_box_20261029_randomized_1558/README.md)使用当轮 RGB 区域、多个深度像素和桌面高度生成接触目标，并重新求解接近、搬运和复位关节路径，完成一次首抓成功。该试验当时使用运行目录中的受监督规划脚本，单点入口当时仍有 10 厘米复用限制；该限制已于 2026-11-02 移除。试验首次状态到复位耗时 13 分 59 秒，未达到 6–7 分钟目标，也不代表已完成随机位置分布的成功率验证。
