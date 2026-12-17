# 使用仿真六轴按键

有两个不同入口。[三相机控制台](../stream/CONSOLE.md)让人点按，也让模型直接选物体和托盘。这里的**屏幕控制台**让模型和人操作同一块 1024×672 的图像面板。模型必须读出热键，逐个移动 X、Y、Z 或 roll、pitch、yaw，开闭夹爪，再选择确认或停止。没有抓取按钮和放置按钮。

## 本机试用

在 Git 根目录使用[独立环境](../transfer/REPRODUCE.md)。需要 DejaVu Sans 常规体和粗体。只用本机仿真。先关闭正在计时的评测和模型服务。

```bash
export SIM="$PWD/.runtime/transfer/venv/bin/python"
export MUJOCO_GL=egl PYOPENGL_PLATFORM=egl OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
"$SIM" -B scripts/rua_screen/webpad.py
```

打开[仿真按键页](http://127.0.0.1:18749/)。点击图中按钮或按对应的 A 到 P 键。一次选择 1–9 步，每步 15 毫米或 5 度。平移坐标以毫米显示，旋转量以度显示。夹爪的 GAP 是净开口，与执行器的原始位置不同。Esc 可独立停止，重置后仿真场景和按键排布会改变。手动接管会丢弃待处理的模型结果。

要启用本地模型，先结束上面的进程，再单独执行下段。将 `27b` 换成 `4b` 可使用小模型。服务按权重与进程身份校验。进入页面后可输入「保持夹爪张开，只把 X 调到 45 毫米，其他轴保持原样，到位后确认」。也可在等待模型返回时输入新的完整要求。浏览器里的确认仅代表操作者选择了 DONE。

```bash
"$SIM" -B scripts/rua_screen/webpad.py --model 27b --mode anchor
```

## 控制与提示如何分开

| 条件 | 给模型的资料 | 输出与执行 |
|---|---|---|
| `pixels` | 面板与用户文字 | 热键和步数 |
| `legend` | 加上与图中相同的文字按键表 | 热键和步数 |
| `readback` | 面板与用户文字 | 读回六轴当前位置 NOW、下一路点 AIM，再选热键和步数 |
| `checked` | 同上，若被拒会收到原因 | 读数明显不符或该键不能缩小模型自己指定的距离时，拒绝并重问 |
| `hold` | 同一面板和用户文字，说明按键如何松开 | 模型指定 NOW、AIM 和一个热键。执行器仅在选中轴上按最近可达步数松开，最多九步。方向错仍拒绝 |
| `memory` | 在 `hold` 基础上保留同一指令下模型已实际发出的按键与它当时自己写的 AIM | 不保存被拒提议为已完成动作，指令更新即清空。当前面板仍需重新读取 |
| `field` | 选择一条轴、读出该轴的 NOW、指定 AIM，最后读出该方向的热键。其他按钮只报名称和热键 | 复核热键、轴、方向和读数后按同一规则自动松开。保留近期已执行记录。停止键总是生效 |
| `anchor` | 与 `field` 一样每次选择一个按键。附上当前指令开始时的面板，首帧可见的全部测量行、当前编码器、开口与按键表有文字副本 | 提示区分夹取高度和最终举起高度。更改指令时清除旧面板。没有自动选取目标行 |

全部模式有通用操作说明，包括手指对准、开合和抬升策略。读回、检查、自动松开和历史提示是不同程度的辅助。XYZ、角度和可见物块的顶面测量在图里公开显示。手臂遮挡时可见部分不一定能代表物体中心。没有把场景编号、哪个块是答案、期望按键、物体真值或评分结果放进请求。模型通过屏幕上的字母操作，程序将字母映射到按键中心像素，再通过与手动点击相同的命中测试。没有测试鼠标定位精度，也没有让模型访问浏览器 DOM。

## 核验与新推理

[逐回合判分](RESULTS.md)和实验批次（本地 `study.json`）区分开发与后续测试。第一行只用标准库。第二行在独立仿真环境中复核渲染、命中、动作和实际送给模型的请求。可以把批次换成清单中同版的其他条目。无需运行模型。

```bash
python3 -BS scripts/verify_rua_screen.py
"$SIM" -B scripts/verify_rua_screen.py --simulate anchor-test-27b-h
```

新推理使用[模型启动说明](../transfer/REPRODUCE.md)里的 `M`、`SIM` 和 `server`，每个计时批次独占推理。下例适用于已有预登记的候选代码与字体。`out` 需为新的目录。服务启动和首次 EGL 初始化不计入单轮请求时间。

```bash
out=$(mktemp -d "$PWD/runs/rua-buttons.XXXXXXXX")
for mode in pixels legend readback checked hold memory field anchor
do
  "$SIM" -B scripts/rua_screen/match.py --profile "$M" --mode "$mode" \
    --split dev --server "$server" --out "$out/$mode-dev"
  "$SIM" -B scripts/rua_screen/match.py --profile "$M" --mode "$mode" \
    --split test --server "$server" --out "$out/$mode-test" \
    --prior "$out/$mode-dev" --lock docs/agent-rua/screen/protocol.json
done
```

每条指令最多 12 次决策、390 个 50 毫秒的控制周期，画面最长有效 1.8 秒。超时、被退回、过期和改口时已在途的结果均保留。故障后复用同一输出目录须加 `--resume`，只从未产生完整记录的第一条接续，保存前缀哈希和中断时的图像摘要。不得挑选完成过的任务重做。
