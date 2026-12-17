# 用同一个控制步的第二视角检查商品身份

在 Git 根目录使用[环境和版本](../transfer/REPRODUCE.md)。推理、评分、回放彼此分离。`episodes.jsonl.xz` 保存实际调用记录、相机及请求哈希、末端反馈、控制轨迹和独立裁判序列。原始 RGB-D、权重和场景需本机另备。存档内的调度顺序用于回放，不能重新测出原来的墙钟耗时。

## 哪些信息有变化

- 基线复用[单次选取和连续动作](../compact/REPRODUCE.md)的工具、深度和复测。开发组取此前 `novel` 中的 0、5、20、23、25、30、31、32、34、36 号，包含已知失败。新组按[预登记](protocol-base.json)使用 Object 每项 10–12 号和 LIBERO-10 的 0、1、7 项各 4–6 号初态。索引从零开始。仍执行单件 300 步、双件 520 步的预算，含稳定和思考期间的等待。
- `twin`、`angles`、`sweep` 使用相同的双栏卡片，每个符号对应同一个度量区域。`twin` 重复正面。`angles` 用 [rig.py](../../../scripts/rua_viewpoint/rig.py) 在同一物理步切换渲染视角并恢复，MuJoCo 方位 232°、俯仰 −43°、1280 × 1280。用渲染外参、光学深度和标定反投影到桌面，用正面估得的商品包围区域挑选像素。可见点不足时保留空位。对模型只给指令、标记图和商品图。没有用物体 ID、贴图字典、真值姿态或任务索引选择抓取点。
- [sweep.py](../../../scripts/rua_viewpoint/sweep.py) 只在原净空检查拒绝时，从 Panda 手掌碰撞网格生成垂直下探凸包，对点云留 4 毫米余量。细长物体沿长边最多偏移 26 毫米，旋转时重新核对夹爪所需开口与工作区。只检查可见部分的下探净空。抓持物、手指、遮挡背面和机械臂全程仍可能发生碰撞。两种双视角方式共享模型输入。
- 复核器重新读取任务目标并逐条计算[结果](RESULTS.md)，核验开发版与登记版配置一致、初态和原始图像逐项一致、同一种图卡跨模型像素一致、同一模型的两种双视角请求逐字节一致。单图与双栏卡片传入的信息量和排版不同。

## 查证

```bash
report=docs/agent-rua/viewpoint
python3 -BS scripts/verify_rua_compact.py --report "$report"
"$SIM" -B scripts/verify_rua_compact.py --report "$report" \
  --libero-source "$LIBERO_SOURCE" --simulate angles-followup-27b-a sweep-followup-27b-a
```

## 新采集

单独启动相应[本机服务](../transfer/REPRODUCE.md)，令 `server` 为其 `server.json` 绝对路径。使用相同软件、协议和模型时可重用登记文件。示例为一个条件。Fast-RUA 使用 [同一本机转换版本](../revision/CHECKPOINT.md) 和 `protocol-fast.json`，模型名为 `fast`。每个模型都跑 `single twin angles sweep`，每种都先完成开发。若有变更，在四种开发条件完成后用 `--register 4b 27b --out 新文件` 登记新版本，保留旧的首次结果。

```bash
folder=$(mktemp -d "$PWD/runs/viewpoint.XXXXXXXX")
model=27b
mode=sweep
runner=scripts/rua_viewpoint/panel.py
"$SIM" -B "$runner" --model "$model" --mode "$mode" --split dev \
  --server "$server" --out "$folder/$mode-dev-$model-a"
"$SIM" -B "$runner" --model "$model" --mode "$mode" --split followup \
  --server "$server" --prior "$folder/$mode-dev-$model-a" \
  --lock docs/agent-rua/viewpoint/protocol-base.json --out "$folder/$mode-followup-$model-a"
```

若中断，只向相同命令增加 `--resume`。会检查完整前缀并单独留存未完成的图像和事件。收齐全部条件后，在新的报告目录按 `study.json` 组装组名、协议和重启清单，复制登记文件，再以 `--report 新目录 --pack-root "$folder" --libero-source "$LIBERO_SOURCE"` 生成压缩档。避免写回本次归档。
