# RoboDojo 的任务、材料与实测覆盖

运行覆盖明细（本地 `coverage.json`） · [官方任务与布局依赖](catalog.json) · [资产清单](assets.json) · [本机实测总览](../../PROGRESS.md)

## 怎样算跑完

依照[所用版本的评分汇总程序](https://github.com/RoboDojo-Benchmark/RoboDojo/blob/1c1755931445fa74c4ccf3a6dcd240fc9bf2f85e/scripts/internal/summarize_result.py)，每个策略在同一种机器人上需完成 42 个任务和 3 个种子的 126 个组合。每组种子里，30 个普通任务各 50 局，12 个泛化任务各取基础版前 25 局、随机变体前 25 局。合计 6,300 个位置。

单独完整跑完 50 局基础叠积木可以报告该基础任务的实验结果。它属于 12 个泛化任务，只有前 25 局填入覆盖表，另外 25 个位置必须来自对应的随机变体。按语言叠积木是另一项独立任务，每个种子取 50 局。不同控制器、模型、纯语言试验、改口试验和预设失手的压力试验不能互相填补名额。只看每题种子 0 的首个基础布局可说明覆盖广度，下结论时必须与跑完全部种子的任务数分开。

[复核程序](../../../../scripts/verify_rua_dojo_coverage.py)对每个正式采集批次重算原生分数。单次实验重复出现同一布局，或者试图用两个批次拼同一个种子下的同一版本，都会报错。分组表示本地控制器家族。中断、版本变动和硬件分配仍按批次记录，覆盖数不能自动换成同一策略的排行榜分数。开发用过的布局不作为新泛化证据。详情见[结果与限制](../RESULTS.md)、[中断与软件调整](../MATERIALS.md)。

## 材料核对

已分别核对 42 项基础任务在种子 0 首个布局的预置场景和共享依赖。去重清单共 853 项，4,385,642,222 字节，含 42 个布局。相机支架引用的三种网络材质已有[独立本地副本](../COMPATIBILITY.md)。资产准备完成、物理环境启动、发出第一条控制和原生任务通过分开计数。不会把没有成绩的任务自动记成失败。

### 全部布局和第二台机械臂

2026-12-16 21:09 UTC 已完成单独目录的只读复核。材料来自[固定版本](https://huggingface.co/datasets/RoboDojo-Benchmark/RoboDojo/tree/7289160159f99f9a65d3dc56921b053e14676326)。按评分规则展开为 162 组物理场景，包含 900 个随机变体。随机和基础两组会在评分时合并，所以任务与种子组合仍为 126 个。

| 本地核对项目 | 路径数 | 文件总字节 |
|---|---:|---:|
| 公开布局 | 6,300 | 93,429,288 |
| 评分布局引用的模型、材质、运动等依赖 | 6,527 | 39,880,530,942 |
| 两者合计，按长度和 SHA-256 去重 | 9,370 | 27,823,957,016 |

只解析场景文件会漏掉第二台机械臂。对照任务配置，另有 95 个 Franka 文件和 235 条运动文件，分布在模仿排序 195 条、麻将开杠 4 条、井字棋 36 条，均已包含在以上依赖中。三项均补做了至少一局策略实测。最初两次启动失败时没有原生策略分数，详见[兼容性记录](../COMPATIBILITY.md)。

[逐组完整性](complete.json) · [内容去重与第二台机械臂配置](payloads.json) · [全部 12,827 个路径、长度和文件摘要](required.json.xz)。独立材料目录在本机 `.runtime/robodojo-sim/eval-complete` 下，与正在运行的评估目录分开。清单里没有分数或策略输入。通过检查表示所列文件逐项存在且匹配版本，不保证引擎能执行所有物理类型，也不增加策略的测试覆盖数。

## 复验

前两行在仓库根目录用标准库运行。后两行需要本机相同版本的官方仿真代码、带 USD 支持的环境和已准备好的材料。`EVAL` 是 RoboDojo 的检出目录，`S6PY` 是独立环境的 Python。这里只检查清单和分数，不启动机器人策略或提交成绩。

```sh
python3 -BS scripts/verify_rua_dojo.py
python3 -BS scripts/verify_rua_dojo_coverage.py
python3 -BS scripts/verify_rua_dojo_coverage.py --bench "$EVAL"
d=docs/agent-rua/dojo/range
"$S6PY" -B scripts/rua_dojo/catalog.py --bench "$EVAL" --lock "$d/assets.json" --out "$d/catalog.json" --verify
```
离线复核全量清单时，第一行只用标准库，比较评分配额、首批清单和全量校验和。第二行再校验任务配置、第二台机械臂的引用，以及独立目录的所有文件内容。`INVENTORY` 指固定发布版本带 LFS 大小和摘要的本地清单，`MATERIALS` 指 `eval-complete` 目录。两条命令都不下载材料。

```sh
python3 -BS scripts/verify_rua_materials.py
python3 -BS scripts/verify_rua_materials.py --bench "$EVAL" --root "$MATERIALS" --inventory "$INVENTORY"
```
