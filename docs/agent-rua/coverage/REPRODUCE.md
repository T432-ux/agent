# 逐初态核对覆盖范围

采用[双视角及避让实验](../viewpoint/REPRODUCE.md)的 `sweep` 策略、同一代码、引擎、原生初态和评分门槛。包括额外的斜视 RGB-D 相机、几何预检与结果复测。这是带观测和本地控制器的系统测试。按任务与初态连接，保留以前的成功和失败。每个模型和控制器对每个初态只保留一个结果。首批已记录的 35 个 Object 和 14 个 LIBERO-10 记录不再采集。覆盖组新增 465 和 136 个槽位。之前其他开发实验见过的低编号初态也不列入新初态。

- Object 取 10 条指令，各 50 个官方初态。新初态 13 至 49，共 370 个。
- 双件取放只含 LIBERO-10 的索引 0、1、7，各 50 个。新初态 7 至 49，共 129 个。其他七项使用另一套能力和不同预登记，单列。
- 原生以最后一步的基准谓词为准。严格成功还要求最后十步均成功、确有搬运、控制器有足够独立证据、没有移动其他商品。详见[评分实现](../../../scripts/verify_rua_compact.py)。
- 发生超时、拒绝、错动或证据不足均保留。打开相机、调用模型和等待回复的时间与仿真步数分开核算。

## 核验

标准库检查无需模型文件和 GPU。要重算 BDDL 目标，另加 `--libero-source "$LIBERO_SOURCE"`。下面的 `model` 取已经采集的部署名。

```bash
model=27b
python3 -BS scripts/verify_rua_coverage.py --model "$model"
python3 -BS scripts/verify_rua_witness.py --model "$model"
python3 -BS scripts/verify_rua_grid.py --model "$model"
```

使用[本机仿真环境](../transfer/REPRODUCE.md)复核物理步骤和图像摘要时，在上述命令中以 `"$SIM" -B` 替换 `python3 -BS`，并在命令末尾追加 `--simulate`。第一条还需指定 `--libero-source "$LIBERO_SOURCE"`。检查所有 650 个初态还应重放单列的 49 个视角实验。重放只使用存档的回复和控制，不计新得分。

## 采集与归档

在新的临时目录中按[视角实验步骤](../viewpoint/REPRODUCE.md)获取该部署的 `sweep` 原始记录，令 `U` 指向这些文件的父目录，`view_report` 指向相应视角归档，`server` 指向已启动服务的 `server.json`。先登记两组，再启动采集。

```bash
Z=$(mktemp -d "$PWD/runs/coverage.XXXXXXXX")
runner=scripts/rua_coverage.py
for g in objects pairs; do
    "$SIM" -B "$runner" --register --model "$model" --group "$g" --out "$Z/lock-$g-$model.json"
done
for g in objects pairs; do
    "$SIM" -B "$runner" --model "$model" --group "$g" --lock "$Z/lock-$g-$model.json" \
        --dev "$U/sweep-dev-$model-a" --followup "$U/sweep-followup-$model-a" \
        --server "$server" --out "$Z"
done
python3 -BS scripts/verify_rua_coverage.py --report "$Z/report" --viewpoint "$view_report" \
    --model "$model" --pack-root "$Z" --libero-source "$LIBERO_SOURCE"
```

中断时向采集命令追加 `--resume`，保留被打断的原始片段并校验已完成前缀。不能挑掉不满意的结果。`--simulate` 后可给特定批次名。检查器同时拒绝重复或缺少的初态。

## 摆放后的证据

只枚举所有动作都执行完、最后一次放置未确认的回合。既不按原生得分筛选，也不重写结果。`verify_rua_witness.py` 用完全相同的物理动作，在抓取前与最终时刻读取腕部及侧方视角。`verify_rua_grid.py` 只复核已有前视和腕部证据。只有实际测到原物体、落点有充分新增高度、原位置所有投影采样都来自高处或支撑面、且按最长边 4 毫米划分的每个内部网格都有支撑面实测点时才追加确认。任何物体高度的残留点、低于平面的异常或未覆盖的格子都会阻止追加确认。保留抓取前的占用作阴性对照。

[网格实验登记](grid-plan.json)在检查 27B 记录后形成，所以 27B 仅作为开发对照。使用其他部署前固定脚本与参数。即使两个部署共用同一初态，新模型上的复核仍然只有有限的独立性。归档时用 `--create --simulate` 和同一份登记文件，另传 `--coverage` 和 `--viewpoint` 指向相应本地归档。腕部与侧方脚本另传 `--out` 指向覆盖归档。也可给网格检查传含有 `coverage` 和 `viewpoint` 两个子目录的 `--raw`，逐帧检查原始图像、时序和哈希。
