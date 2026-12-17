# 补齐 LIBERO-90 的初态

本机逐个读了五个子套件的初态文件。每个任务有 50 条不同的初态序列。四个各含 10 个任务的小套件共 2,000 局，LIBERO-90 还有 4,500 局。每个部署单独核对 6,500 个任务与初态的组合。登记的数量代表实验安排，只有通过原始记录校验、实际计分的回合列入结果。

[混合入口](../PLAN.md)本来只在 LIBERO-90 安排 14 个开发任务和 67 个迁移任务。为避免重跑，保留全部 81 个初态 0 的首次结果，新增 `extra-00` 只测先前其他实验接触过的另外 9 个任务。其余初态各自构成含全部 90 个任务的批次，用 70321 加初态编号作种子打乱顺序。初态 1–4 属于 `near`，45–49 属于 `far`，5–44 属于 `middle`。原始 22 个开发例中另外 8 个与四个小套件重叠，统一汇总只取小套件登记后的首次成绩。开发与迁移另列。

[预登记清单](protocol.json)在 2026-12-16 13:37 UTC 固定三种部署各 50 批。复用[原控制器](../../../../scripts/rua_unified/controller.py)的指令、图像、提示、工具、拒绝后的调整规则与总步数。仅在调度侧增加[分组](../../../../scripts/rua_extension.py)和[断点续跑](../../../../scripts/rua_mix_runner.py)。选择工具和执行的代码接收不到分组信息。主部署为通用 27B。Fast-RUA 曾在 LIBERO 上训练，所有结果都按具体部署注明。无法从这些数据认定陌生物体已能普遍处理。

## 如何重做

按[混合入口复核](../RESULTS.md#复核)准备同一模型服务。使用未占用的输出目录。`--group` 可选择一个或多个批次，`fill` 指补入初态 0 的 9 个任务。例如在仓库根目录中运行

```bash
"$SIM" -B scripts/rua_extension.py --register 27b 4b fast --group fill near far middle --out "$lock90"
"$SIM" -B scripts/rua_extension.py --model "$model" --group fill --server "$server" --protocol "$lock90" --out "$raw90"
```

[批次核验](../../../../scripts/verify_rua_unified.py)采用 `rua-extension-1` 的报告清单，独立重建每个任务的顺序、需要操作的物体集合、动作轨迹和得分。[合并核验](../../../../scripts/verify_rua_suites.py)读取原始和追加的两套已验证档案，要求除新增的两个调度文件外源代码摘要、推理端点、软件版本、环境、视角、预算与工具完全相同。仅在覆盖完整时给出总成绩。
