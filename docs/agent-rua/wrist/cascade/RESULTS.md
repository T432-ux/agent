# 用连续实拍视频检查每次都问 27B 是否值得

**在 RoboDojo 的腕部开合检测中，推荐连续更新九帧测量。** 取同样 18 个任务的第 37 号示范，九帧几何跟踪和按需使用 27B 的策略各通过 141/153 对。两种方法各自多答对 2 对，另有 10 对都错。保留大模型用于听懂任务、选择物体和处理反馈。在本面板里，开合检测每次都调用它的收益很小。

[首次实拍研究](../RESULTS.md) · [本次样本](protocol-repeat.json) · [决策规则登记](lock.json) · 逐平台汇总（本地 `summary.json`） · 连续处理和逐窗口统计（本地 `rolling.json`）

## 先定规则，再用新示范对照

来自 [RoboDojo_real 的固定版本](https://huggingface.co/datasets/RoboDojo-Benchmark/RoboDojo/tree/7289160159f99f9a65d3dc56921b053e14676326/data/RoboDojo_real)。每个末帧有两种真实历史。长历史横跨 48 个帧间隔，发生了明显的开合。短历史跨 8 个间隔，已经稳定。两问都对才通过一对。配对依据文件、相机侧和末帧位置，输入顺序已打散。[选窗器](../../../../scripts/rua_wrist/windows.py)对所有 0 到 12 帧的对齐偏差都要求信号满足条件。该组检验的是同任务另一条示范。前一组是任务留出，分母和难度不同。

| 输入或策略 | 全对 /153 | 正确窗口 /306 | 闭 /70 | 开 /83 | 稳 /153 | 稳定时误报 | 方向颠倒 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 五帧测量 | 140 | 293 | 66 | 80 | 147 | 6 | 7 |
| 九帧测量 | 141 | 294 | 68 | 81 | 145 | 8 | 3 |
| 五帧加测量交给 27B | 140 | 293 | 67 | 81 | 145 | 8 | 3 |
| 先测量，有疑问再问 27B | 141 | 294 | 67 | 81 | 146 | 7 | 3 |
| 上一行需调用模型时改为拒答 | 102 | 249 | 53 | 52 | 144 | 5 | 0 |

[决策实现](../../../../scripts/rua_wrist_gate.py)先处理五帧。两侧运动差异大于 32 像素、接近搜索边界或缺测时再看九帧。若仍不可靠或答案冲突，才让通用 27B 看五帧和测量。243 个窗口直接给出结果，11 个通过补帧确认，52 个交给模型。与每次都问相比，实际决策路径减少了 254/306 次请求（83.0%）。为了保留公平对照，决策计时结束后补齐未调用的对照，实验总共仍执行了 306 次真实模型请求。

计时从已解码图像开始。按需调用的 P50 为 10.71 毫秒，P95 为 599.58 毫秒。全量调用分别为 565.30 和 590.73 毫秒。按需计算大幅降低中位数，尾部依旧受模型制约。单看最难的 52 个窗口，五帧测量、九帧测量、27B 的正确数分别是 44、47、45。

## 逐帧处理时怎样复用这批证据

[连续跟踪程序](../../../../scripts/rua_wrist_stream.py)逐个读取全部 36 路录像，合计 33,448 帧。每次只传入一帧和连续序号。对每路相机按步距 1 和 6 分别计算边缘位移，每来一张只追加两个新位移，保留有限历史。遇到帧号跳变先清空。每个时间点输出短、长两种判断。历史信号和文件名都没有进入跟踪器。最后在原先的 153 个末帧重建 306 份完整测量，逐项哈希与独立取九帧的结果完全相同。

扣掉每路最初的 48 帧，31,720 次更新的 CPU 计算时间中位数 3.89 毫秒，P95 为 4.18 毫秒。包含从已读 JPEG 字节解码后为 4.95 和 5.36 毫秒。实际逐路顺序处理，OpenCV 单线程。计时不含文件读取、采集历史所需的时间、硬件通信和应用调度。不能据此断言机器人在 5 毫秒内识别了刚开始的动作。

另在全部滑动窗口中作探索性诊断。对每个时间点，所有对齐下净变化都至少 0.15 且同向时标开合。覆盖所有对齐的整个区间波动不超过 0.02 时标稳定。其余忽略。短窗的稳定误报 604/25,480（2.37%），长窗 608/17,897（3.40%）。长窗明确开合时方向正确 7,043/7,268（96.90%）。连续窗口高度重叠，长窗也可能含中间折返，只用于分析误报和方向。以上都是腕相机开合判断，无法替代任务是否抓稳、是否拿对或官方操作成功率。

## 复核

在工程 Git 根目录运行。前两条只需标准库。后续命令重新读取官方 HDF5 并重建像素、请求和完整时间序列。计时保留首次运行值。

```bash
python3 -BS scripts/rua_wrist_gate.py
python3 -BS scripts/rua_wrist_stream.py
export DATA="$PWD/.runtime/dojo"
export SIM="$PWD/.runtime/transfer/venv/bin/python"
export REPORT="$PWD/docs/agent-rua/wrist/cascade"
python3 -BS scripts/fetch_rua_wrist.py --data "$DATA" --protocol "$REPORT/protocol-repeat.json"
"$SIM" -B scripts/rua_wrist_gate.py --data "$DATA"
"$SIM" -B scripts/rua_wrist_stream.py --data "$DATA"
```

若要重新推理，先按[迁移说明](../../transfer/REPRODUCE.md)启动 27B，指定本次 `server.json` 的绝对路径为 `SERVER`，新建空目录设为 `OUT`。下面只读取本地录像。

```bash
"$SIM" -B scripts/rua_wrist_gate.py --protocol "$REPORT/protocol-repeat.json" --data "$DATA" \
  --lock "$REPORT/lock.json" --server "$SERVER" --out "$OUT/cascade"
python3 -BS scripts/rua_wrist_gate.py --pack-root "$OUT/cascade" --report "$OUT/report"
"$SIM" -B scripts/rua_wrist_stream.py --record --source "$OUT/report" --report "$OUT/report" --data "$DATA"
```
