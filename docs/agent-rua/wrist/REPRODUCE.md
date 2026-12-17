# 从 RoboDojo 实拍腕相机复核开合反馈

**问题是画面中两指间距刚刚发生了什么变化。** 同一个末帧可以对应刚刚闭合和已经稳定两个正确答案。[实验结果](RESULTS.md)中把这一对都答对才记一对。夹爪的开合不证明抓到了指定物体，也不证明放到了指定位置。

## 来源和抽样

[RoboDojo 官方仓库](https://github.com/RoboDojo-Benchmark/RoboDojo)区分仿真与实机测试。[官方公开数据](https://huggingface.co/datasets/RoboDojo-Benchmark/RoboDojo/tree/7289160159f99f9a65d3dc56921b053e14676326/data/RoboDojo_real)在数据集卡片标注 [Apache-2.0](https://huggingface.co/datasets/RoboDojo-Benchmark/RoboDojo)。本地读取该版本 18 个实拍任务各自第 0 条 HDF5，合计 2,778,644,144 字节。实验包只保留索引、文件与请求哈希、派生的开合序列和数字记录，下载图像不随仓库分发。没有向设备发送动作，没有提交官方测评。

- 开发使用 `cap_pen`、`cover_blocks`、`stack_bowls` 各一条，涵盖 Piper X、ARX X5 和 Piper。其余 15 个任务按文件名一次纳入，左右腕相机分开处理。使用已公布的训练示范做本地任务留出。没有使用 RoboDojo 隐藏测试集。通用基座模型训练时是否看过这些场景未知。
- HDF5 中的 `state/{side}_ee_joint_states` 仅供选窗和复核，不读 `action`，不向模型提供任务名、动作、相机编号、索引、时长、轨迹或示范指令。监督信号是开合通道相对变化的正负。外观输入仅来自 `vision/cam_{side}_wrist/colors`，一次请求对应同一腕相机的一段历史。
- 早期测试直接按帧对齐。用开发记录逐帧求两侧边缘的水平位移差，截到 ±23 像素。两侧相关性低或明显不对称的位移归零。与记录的开合一阶差分计算相关，探测 −15 到 +15 帧的峰值。六路峰值偏移为 8、10、2、2、2、10 帧。相关峰混合了接触、运动、拍摄、压缩和记录过程，无法据此推算硬件时延。没有拿这个结果给保留集逐条校时。
- [选窗代码](../../../scripts/rua_wrist/windows.py)要求在 0 至 12 帧的每一种偏移下，长窗始末相隔 48 帧，通道净变大或变小至少 0.15，短窗始末相隔 8 帧，后方稳定区间的通道范围不超过 0.02。单位为记录值。每对都使用自然历史和同一末帧，分别等间距采 5 个位置。每侧每种方向最多三对，按最小变化幅度从大到小选，不让同侧长窗口重叠。保留集共 132 对。过滤依据仅为记录通道，未依据图像质量、模型输出或测量置信度筛选。窗口是事件抽样，不能代表所有时刻。跨度不同也可能从背景移动量泄漏线索。
- `last` 对同一末帧只真实推理一次，答案复用给两条历史。`pair` 看首尾，`clip` 看五帧，`measured` 另给间距的四个增量。给模型的图像统一为 320×240，按时间顺序发送，不附持续时间。快捷回复 `C/O/S` 分别代表变窄、变宽、稳定。每次都是独立请求，不向下一条透露之前的答案。
- [纯视觉估计器](../../../scripts/rua_wrist/motion.py)在 640×480 腕相机的下部对两个深色指垫分别做水平模板匹配。如果两侧变化相近，使用相对位移。若差异较大，使用较可靠的一侧估计总变化。最高匹配度低于 0.32 时记缺测。五帧四段增量和的绝对值不超过 12 像素视作稳定，缺测直接判错。该方法依赖横向运动、固定视角和深色指垫。数字增量来自原始分辨率，因此与 `clip` 相比同时改变了表示和局部分辨率。
- 开发过程保留了误差。最初未考虑对齐偏移的 24 帧长窗加边缘匹配只对 33/54。加入保守对齐后采样本身改变。新的 48 窗口上，五帧边缘法 38/48，逐帧累计边缘法 40/48。比较了不同高度、暗部阈值和导数操作，最终固定 325 至 454 行、灰度阈值 90 和暗部强度匹配。多个候选在开发组都能达到 48/48。不得将多次调试当作独立复验。

## 重新核对

在 Git 根目录执行。第一条只需 Python 标准库。其余需要[独立仿真环境](../transfer/REPRODUCE.md)的 Python 和 HDF5、OpenCV。原始目录已具备文件时按哈希复用。校验器独立重新选窗，并用左右腕的实际帧重建所有图像、视觉测量和发往模型的请求字节。

```bash
python3 -BS scripts/verify_rua_wrist.py
export SIM="$PWD/.runtime/transfer/venv/bin/python"
export DATA="$PWD/.runtime/dojo"
for part in dev unseen
do
  python3 -BS scripts/fetch_rua_wrist.py --data "$DATA" \
    --protocol "docs/agent-rua/wrist/protocol-$part.json"
done
"$SIM" -B scripts/verify_rua_wrist.py --data "$DATA"
```

## 重新推理

服务启动和关闭按[本机命令](../transfer/REPRODUCE.md)。`M` 可取 `4b` 与 `27b`，每次只启动一个，`server` 指向本次服务的 `server.json`。启动前先在新的空目录准备一次样本。现有协议不可覆盖。

```bash
W=$(mktemp -d "$PWD/runs/rua-wrist.XXXXXXXX")
for part in dev unseen
do
  cp "docs/agent-rua/wrist/protocol-$part.json" "$W/"
  "$SIM" -B scripts/rua_wrist/run_wrist.py --prepare "$W/protocol-$part.json" \
    --data "$DATA" --out "$W/$part"
done
"$SIM" -B scripts/rua_wrist/alignment.py --data "$DATA" \
  --protocol "$W/protocol-dev.json" --out "$W/lag.json"
```

每个模型分别执行下段。服务重启会影响缓存，保留第一条请求。已完成的批次不可覆盖。中断只允许复用逐条核对请求的完整前缀，保留重新启动前的哈希。

```bash
for part in dev unseen
do
  for mode in last pair clip measured
  do
    prior=()
    if [[ "$part" != dev ]]; then prior=(--prior "$W/$M-dev-$mode"); fi
    "$SIM" -B scripts/rua_wrist/run_wrist.py --study "$W/$part" --data "$DATA" \
      --profile "$M" --mode "$mode" --server "$server" \
      --out "$W/$M-$part-$mode" "${prior[@]}"
  done
done
```

两模型都完成后重新计分，`--data` 可省略。这样只检查所存记录。另有一次开发之后、模型评估之前单独测的纯几何耗时，只含已解码图像到分类结果。重新打包不会自动重用该测时。

```bash
python3 -BS scripts/verify_rua_wrist.py --pack-root "$W" --report "$W/report"
"$SIM" -B scripts/verify_rua_wrist.py --report "$W/report" --data "$DATA"
```
