# 相机支架的本地材质与中断记录

这是 [Isaac Sim 6.0.1 兼容运行](COMPATIBILITY.md)的另一项环境差异。首次按语言叠块的 27B 运行在完成 28 个布局后进程中断。下一次启动在生成策略帧前中断，随后一次重启虽然加载了官方断点，但在重置场景时等待网络接口。Kit 日志停在加载相机支架、建立 S3 读取服务的位置。该进程的 `OC http` 线程等待 `rtnl_dumpit`，同机其他程序也在等待系统网络锁。只停止了本次试验启动的服务和仿真。没有改主机网络、驱动或官方断点。停止后有线程处在内核不可中断等待状态，显存仍被占用。不能将这种异常归为策略不会叠块。

## 资源来源

读取已固定的 RoboDojo 资产子集，发现相机支架的 USD 引用三份云端 MDL。可以从 OpenUSD 的 [Crate 文件实现](https://github.com/PixarAnimationStudios/OpenUSD/blob/dev/pxr/usd/sdf/crateFile.cpp)和[压缩实现](https://github.com/PixarAnimationStudios/OpenUSD/blob/dev/pxr/base/tf/fastCompression.cpp)定位令牌表。本机查的是 `Assets/Object/RoboDojo/Geometry/camera_stand/00000/object.usd`。在此前成功加载同一支架的时间段，本机 Omniverse 客户端缓存了三份 MDL 和六张 PNG。用 MDL 的声明及其纹理引用、缓存写入顺序和通道特征对应文件，法线图、颜色图和 ORM 图各两张。三个材质为 Aluminum Anodized、Aluminum Cast 和 Plastic ABS。

[本地材料清单](../../../scripts/rua_kit_cache/materials.py)按文件内容的 SHA-256 寻找这九项并复核。[Kit 扩展](../../../scripts/rua_kit_cache/exts/rua.materials/rua/materials/__init__.py)将该版本的材质 URL 前缀解析到独立目录。参考 [Omniverse Client 的 set_alias 接口](https://docs.omniverse.nvidia.com/kit/docs/client_library/latest/docs/python.html)和 [NVIDIA 的本地资产说明](https://docs.isaacsim.omniverse.nvidia.com/latest/installation/accessing_assets.html)。[启动脚本](../../../scripts/rua_kit_cache/launch.sh)为这个模拟进程单独设置用户配置和缓存目录，退出扩展时移除别名。没有改 USD、任务、相机外参、环境返回的观测、判据或动作频率。仓库不含材质副本。这里能检查的是与本机先前缓存的内容一致，未取得独立发布方逐纹理的哈希。

复用[安装说明](REPRODUCE.md)和[兼容步骤](COMPATIBILITY.md)配置的变量。从已经加载过上述素材的本机缓存生成独立目录，或将自己取得的对应版本放在相同的相对路径并执行校验。验证缺项时停止，不替换为别的材质。先在空的启动器目录运行。

```bash
export SIX="$RUA_COMPAT_ROOT"
mkdir "$SIX/offline-bin"
ln -s "$PWD/scripts/rua_kit_cache/launch.sh" "$SIX/offline-bin/python"
ln -s "$SIX/bin/python3" "$SIX/offline-bin/python3"
python3 -BS scripts/rua_kit_cache/materials.py --folder "$SIX/materials" \
    --copy-from "$HOME/.cache/ov/client/https"
python3 -BS scripts/rua_kit_cache/materials.py --folder "$SIX/materials"
export S6PY="$SIX/offline-bin/python"
```

`--sim-python` 和仿真启动器的最后一个参数都使用这里的 `S6PY`。登记会附上本地材质校验、启动代码和内存模式。在内存模式为 `1` 的运行中，启动模型前显式设置 `GGML_CUDA_ENABLE_UNIFIED_MEMORY=1`。[llama.cpp 的说明](https://github.com/ggml-org/llama.cpp/blob/master/docs/build.md)列出该选项在 Linux 中的行为。显存吃紧时可能换到系统内存，因此不得把这组延迟当作模型常驻显存的延迟。

## 官方断点

只在已经有一段完整、连续、有评分的官方前缀时续跑。原始策略目录、未完成动作和模拟器自己的 `_result.json`、`_resume_运行编号.json` 必须保留。第一次续跑前从最初目录读取 `run_id` 并显式导出 `ROBODOJO_RUN_ID`。每次使用新的策略输出目录，保持官方运行编号、任务、总回合数、种子、模型和动作配置。命令中的名称指同一原始根目录下的子目录。若使用新的本机材质解析方式，将额外登记写入 `下一段名称-runtime.json`，保留初次登记。记录中每次换环境的部分分开解释。

```bash
python3 -BS scripts/resume_rua_dojo.py --root "$K" --bench "$EVAL" \
    --snapshot "$original" "$next"
export ROBODOJO_RUN_ID="$(cat "$K/$original/run_id")"
export RUA_RUN="$K/$next"
```

使用同一评测入口启动。官方评测器自动读取断点并排除已完成的布局。完成后，将原始登记复制为最后一段的 `protocol.json`。以下例子有两段。存在更多段时，按先后顺序全部列出，包括没有发出任何动作的重启。

```bash
python3 -BS scripts/resume_rua_dojo.py --root "$K" --bench "$EVAL" \
    --join "$original" "$next" --out "$joined"
"$SIM" -B scripts/verify_rua_dojo.py --local-root "$K" --bench "$EVAL" \
    --inspect "$joined" --replay
```

[拼接工具](../../../scripts/resume_rua_dojo.py)只创建新的只读用途视图，指向每个已评分布局的原始策略目录。校验器核对每次中断前的布局 ID、每个评分、累计成功数和该段控制记录的摘要，另存未完成段。只接受官方最终结果里有且仅有一次的布局。记录不连续、评分被替换或策略与评测无法一一对应时不得按此方法拼接。

## 画面可比性

用 seed 0 布局 0 检查本地材质环境。它已用于开发，额外的这次 4B 回合不计入保留结果。逐帧对照（本地 `render.json`）涵盖头部和双腕，所有画面都通过与策略日志的 SHA-256 比对。原环境 4B 与 27B、本地材质环境 4B 都选 B、A、C，由下往上叠放。三次都在第 174 拍完成，动作阶段逐拍相同，关节指令有微小差别。

相对原环境 4B，原环境 27B 在 18 个共同保存时刻的头部 RGB 平均绝对差为 0.46–1.00，本地材质环境 4B 为 5.32–7.22，色值范围为 0–255。第一帧就有差异，不能保证两个环境下得到相同输入。用户缓存目录、渲染初始化和材质路径一同变化，无法单独确定原因。分段记录中断前后的成功数，在同一运行环境下另做新布局配对。即使同一环境也只声称布局和指令相同，不声称像素相同。

本机保留三路原始采样的目录下，以下检查只读文件，第一次创建报告时才加 `--write`。

```bash
"$SIM" -B scripts/compare_rua_render.py --root "$K" \
    --report docs/agent-rua/dojo/render.json dev4-e ordered27-a cache4-a
```

用同一材质环境启动完整 4B 采集时，第一条开发布局也完成了相同的顺序和 174 个动作阶段。新环境内部两次比较（本地 `render-local.json`）的头部差值是 0.83–1.85。可用参数 `--report docs/agent-rua/dojo/render-local.json cache4-a dev4-e ordered4-local` 复核。这两次采集沿用开发 ID 0。

## 恢复后的模型服务故障

再次启动时，旧仿真的一个系统线程仍在内核等待，`nvidia-smi` 仍将 7,469 MiB 显存记在这个进程名下。第一次用本地材质恢复 27B 时启用 llama.cpp 的 `GGML_CUDA_ENABLE_UNIFIED_MEMORY=1`。它能加载模型，但处理第一张头部画面的请求时，CUDA 报告非法内存访问，模型服务退出。客户端超时，官方评测器记录 ID 28 失败且得分为零。该回合有首帧，没有发出控制。原始 ID 28 曾有一次未评分的中断，仅保留在时间线。两段不能当成两道题。

[记录读取](../../../scripts/rua_dojo/records.py)保留该服务故障的首帧文件、服务日志和客户端日志摘要。没有有效命令时不计算动作时长、指令数量或完整模型回复。复核程序要求评分器存在相同编号的超时错误、失败、零分，且两份日志和唯一的首帧符合记录。重放要求故障证据可重建，不构造空动作。对其他缺文件的回合仍然报错。

### 显式的内存分配选项

27B 的下一种候选运行方式关闭统一内存，通过 llama.cpp 支持的 `LLAMA_ARG_OVERRIDE_TENSOR` 选择以 CPU 缓冲区承载的前若干层权重。按本机通用 27B 文件中的张量大小，前 18 层约 4,617 MiB。`-ngl 99` 仍为默认上限，实际位置由额外的环境选项覆盖。该选项会改变数值和耗时，单独登记为 `tensor_placement`。预登记、启动推理和过程核查必须使用同一分配选项。先在已用过的开发画面上验证时间与正确装载。

```bash
export GGML_CUDA_ENABLE_UNIFIED_MEMORY=0
export LLAMA_ARG_OVERRIDE_TENSOR="$(python3 -BS scripts/rua_kit_cache/placement.py --pattern 18)"
# 在同一环境启动 27B 本地服务并生成协议后，开始仿真前检查运行中的选项
python3 -BS scripts/rua_kit_cache/placement.py --server "$service/server.json" \
    --protocol "$K/$tag-protocol.json" --record "$K/$tag-placement.json"
```

续跑使用 `$K/$next-runtime.json` 及 `$K/$next-placement.json`。原始协议检查用原来的启动环境。新进程的分配记录独立保存，不能改写初次登记过的值。检查器只读取这两个环境选项，不归档进程环境。在独立的终端运行其他实验，或在这次服务退出后取消这两个设置。


## 种子 1 的 27B 反馈组

首次进程在 2026-12-16 17:09 UTC 左右结束，任务进程返回码 143，未看到同一时刻的 CUDA 崩溃记录。原因未确定。官方断点显示 42 次成功、3 次失败、0 次不稳定，下一局为 ID 45。首次 ID 45 已执行 185 步但未获评分。使用 `feedback27-one-c18-v2-b` 接续，运行编号未变，沿用原登记和前 18 层 CPU 配置，未改任何策略、模型、材质或仿真器配置。两次运行的分配记录逐字节相同。生成 `feedback27-one-c18-v2-joined` 并对 50 局全部重放策略。联接后的目录名改变，腕部复核程序要求有可核对的断点前缀，原始名称与登记一致，且不能为更改过运行配置的续跑借用原名称。先前登记与评分边界保持原状。
