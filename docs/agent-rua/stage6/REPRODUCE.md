# 第六阶段复验

[研究结果](RESULTS.md) · [登记顺序、阈值与中断处理](PLAN.md) · [查看录像](GALLERY.md) · [第五阶段环境](../stage5/REPRODUCE.md)

[第六阶段发布页](https://github.com/T432-ux/agent/releases/tag/agent-rua-stage6-20261218) · [按批次下载原始资料](README.md) · [全部文件校验值](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/SHA256SUMS)

在仓库或复验包的解压根目录执行。以下对已归档结果的复查不启动仿真，不访问实体硬件，不加载模型权重。请保留 Python 的断言，不用 `-O`。表格以 UTF-8 保存，布局从 0 计数。录像中的一步对应一次模拟观测，不能拿播放器的秒表估算真实响应时间。

**首次复核**建议下载[轻量复验包](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/agent-rua-stage6-review.zip)和[对应的 SHA-256 文件](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/agent-rua-stage6-review.zip.sha256)到同一空目录，依次执行以下命令。包中含复验代码、精简记录、诊断图、示例视频以及 7 个第五阶段对照批次。历史阶段的文档链接需在完整仓库内查看。已经下载轻量复验包的读者无需再补历史记录。

```sh
sha256sum -c agent-rua-stage6-review.zip.sha256
python3 -BS -m zipfile -e agent-rua-stage6-review.zip review
cd review
```

**已检出第六阶段源码**时，本轮各组的精简记录已经在仓库中。跨阶段对照仍需第五阶段的历史记录。可按[第五阶段复验说明](../stage5/REPRODUCE.md)取得[历史精简记录](https://github.com/T432-ux/agent/releases/download/agent-rua-stage5-20261217/agent-rua-stage5-evidence.tar.xz)和[校验值](https://github.com/T432-ux/agent/releases/download/agent-rua-stage5-20261217/agent-rua-stage5-evidence.tar.xz.sha256)。对尚未补过历史记录的新检出目录，在仓库根目录执行以下命令。已有第五阶段记录时跳过解包。

```sh
(
    set -eu
    repo="$PWD"
    cd /path/to/downloads
    sha256sum -c agent-rua-stage5-evidence.tar.xz.sha256
    tar --keep-old-files -xJf agent-rua-stage5-evidence.tar.xz -C "$repo"
)
```

## 只重算结果

Linux 上的 Python 3.10 或更高版本可先做标准库检查。第一条命令读取登记、模型与相机摘要、每一步决策与实际提交、外部物体位姿、按钮行程及模拟器终局，重新生成内容并逐字节核对表格。默认不重写结果。

```sh
python3 -BS scripts/report_rua_stage6.py
python3 -BS scripts/report_rua_plans.py
python3 -BS scripts/report_rua_crossing.py
python3 -BS scripts/report_rua_clarified.py
python3 -BS scripts/media_rua_stage6.py --indices
python3 -BS scripts/media_rua_stage6.py --examples
python3 -BS scripts/verify_rua_stage6.py --inspect transit-held-27b
```

`strict` 对原生任务取本轮登记的原生终局。改写要求、接触前改口和已夹持时改口各有独立的外部判定，原生终局仍按原任务保留。遇到改口前失败时，不存在接受时间。看横移中的详细时序时以 [初始七局](travel.csv)、[跨布局对照](crossing.csv)、[跨布局同句配对](crossing-pairs.csv)、[末组明细](clarified.csv)和[同布局同句对照](clarified-pairs.csv)为准。没有完整答复的事件在通用表里可能没有计时值。不可把空白当成零延迟或成功撤销。

## 离线重放模型回执与相机

在另一台机器上可创建独立 Python 3.10 环境，安装[已测试的依赖版本](../stage5/requirements-replay.txt)。本机使用现有的 `.runtime/transfer/venv/bin/python`。安装依赖时需要本地轮子或软件源，复验过程不需要联网。

```sh
python3.10 -m venv .venv-review
python=.venv-review/bin/python
"$python" -m pip install -r docs/agent-rua/stage5/requirements-replay.txt
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 OPENCV_FOR_THREADS_NUM=1
"$python" -B scripts/review_rua_stage6.py
"$python" -B -m unittest discover -s tests -p 'test_agent_stage6.py'
```

[复验入口](../../../scripts/review_rua_stage6.py)阻止套接字外连，检查已保存的真实模型答复与重新构建的请求是否匹配，离线运行相同判读，核对图片、诊断表、各组分数和示例录像。它不会再向模型提问。要只复核词义和路径，可以用 `"$python" -B scripts/report_rua_clarified.py --language-only` 核对 55 条历史回答，或用 `--validate-words` 同时复核末组实际判读。加 `--probes-only` 只核对诊断与相关依据。部分读图或语言问题复用了同一张图或同一句话，不能按请求条数当作独立任务。

如果已按上文进入复验包根目录，需要从原始图像重放，先将全部 28 个 `*-cameras.zip` 和 `SHA256SUMS` 放在同一空目录。在下列命令中将 `/path/to/downloads` 换成该目录。其他文件只在核对原片或附加诊断时使用。

```sh
(
    set -eu
    frames=$(mktemp -d "$PWD/frames.XXXXXXXX")
    folder=/path/to/downloads
    (cd "$folder" && grep '  .*-cameras[.]zip$' SHA256SUMS | sha256sum -c -)
    for part in "$folder"/*-cameras.zip; do
        unzip -qn "$part" -d "$frames"
    done
    "$python" -B scripts/review_rua_stage6.py --cameras "$frames"
)
```

### 原实验工作站的附加核查

本轮的独立输出根目录为 `runs/rua-stage6.yNdBJO9u`。其中 `exports` 保存每组两份完整归档，`*-cameras.zip` 保存实际被策略读取并记录的三视角像素与必要的未完成片段，`*-videos.zip` 保存模拟器导出的完整回合录像。它们与精简复验包分开。读者若取得原图，可在空目录下解开所有相机包，保留子目录，包括 `restart`。解压后的文件与运行目录无需模型。第五阶段的原图仅用于重查历史夹持。

```sh
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 OPENCV_FOR_THREADS_NUM=1
raw="$PWD/runs/rua-stage6.yNdBJO9u"
earlier="$PWD/runs/rua-stage5.lYxxlWdm"
python="$PWD/.runtime/transfer/venv/bin/python"
"$python" -B scripts/review_rua_stage6.py --cameras "$raw/portable" --earlier "$earlier"
"$python" -B scripts/verify_rua_stage6.py --cameras "$raw/portable" --inspect transit-held-27b
python3 -BS scripts/media_rua_stage6.py --collect --export "$raw/exports"
python3 -BS scripts/media_rua_stage6.py --indices --export "$raw/exports"
(cd "$raw/exports" && sha256sum -c SHA256SUMS)
```

只有第六阶段原图时去掉 `--earlier`。只有原图、没有完整归档时跳过使用 `exports` 的命令。要单独复查亮度和轮廓对照，用 `"$python" -B scripts/probe_rua_exposure.py --cameras "$raw/portable"`，需包含 6.17、6.19、6.21 的原图。事后分析可以独立执行 `"$python" -B scripts/report_rua_boundaries.py`，使用已保存的 14 张原图核对所有未得到完整判读的末组事件。完整重放重新计算所有实际动作、事件、当前阶段、撤销、终局和原图摘要，模型答复按原来的到达步骤注入，不重测延迟。相机表的 `observations` 只数保存了 RGB 的步骤。压缩包里的同步画面每组包含三张图。逐局表另有全部观测次数和命令数。完整视频属于原生模拟器，未给没有终局的片段拼接伪造的录像。

## 在本机另做试验

仅复查已有结果时无需执行以下步骤。依赖[第五阶段适配器与本机部署](../stage5/REPRODUCE.md)、已经核验的 RoboDojo 资源、[兼容环境](../dojo/COMPATIBILITY.md)、已获许可的仿真运行环境和本地 Qwen3.8-27B Q4_K_M。未把模型、原版材质或运行环境放进复验包。以下用于独立仿真，需有完整仓库与依赖。安装链接应在本机评测服务停止时进行，已有入口不覆盖。本机需已按许可完成 NVIDIA 运行环境的确认，脚本只检查现有 `OMNI_KIT_ACCEPT_EULA`，不会替操作者接受。

```sh
base="$PWD/.runtime/robodojo-sim"
policies="$base/RoboDojo/XPolicyLab/policy"
for mod in guarded live steady forms rapid peers sense margins midcourse revised precontact transit crossing clarified; do
    for src in "$PWD"/scripts/rua_"$mod"/Agent*; do
        test -d "$src" || exit 1
        dst="$policies/$(basename "$src")"
        if [ ! -e "$dst" ] && [ ! -L "$dst" ]; then ln -s "$src" "$dst"; fi
        test "$(realpath "$dst")" = "$src" || exit 1
    done
done
out=$(mktemp -d "$PWD/runs/rua-replica.XXXXXXXX")
bash scripts/run_rua_stage6.sh check clarified-held-27b "$out"
```

[启动入口](../../../scripts/run_rua_stage6.sh)有四种模式。根据[汇总表](conditions.csv)的 `group` 栏选择批次，版本与核验摘要见 [PLAN.md](PLAN.md)。

- `register` 在单独输出目录登记。只从校验后已有的离线副本补齐布局和直接依赖。登记不等于已经执行。
- `check` 再核对已有登记及计划中的摘要。上述两种模式均不启动模型和仿真。路径上的已有运行不会覆盖。
- `simulate` 只执行一个指定批次，模型监听回环地址，评测后关闭。会产生新的观测和结果。复测过的布局仍属开发样本。使用既有环境时可执行 `bash scripts/run_rua_stage6.sh simulate clarified-held-27b "$out"`。
- `resume` 只支持记录过的中断形式，需要原始游标、已有终局和完整前缀。Rapid、Sense-words 和 Margins-patterns 在 `restart` 下续跑，Sense-stack 在 `resumed-sense-stack-27b` 下续跑。原已完成内容必须保持一致。具体步骤见 [PLAN.md](PLAN.md)。

补齐材质的原生随机堆叠组沿用 AgentPrecontact 入口，`rua_restored` 只负责额外依赖检查和启动，不作为同名策略再链接一次。已安装的公共模板不会被自动移除。复核旧条件优先读原录像和相机，不允许把新环境当作旧环境启动。已有资源和日志时可核查每个材质模块、引用及模拟器中的着色错误。

```sh
python3 -BS scripts/rua_restored/materials.py --cache "$raw/templates" --install "$base/assets"
"$python" -B scripts/report_rua_materials.py --raw "$raw" --bench "$base/RoboDojo" --cameras "$raw/portable"
```

模板缓存不存在时，材料工具的 `--download` 参数只请求锁定版本的原始模板并验证文件长度与摘要。完整离线试验还需要[原版资源准备](../dojo/REPRODUCE.md)与[离线渲染配置](../dojo/MATERIALS.md)。没有该依赖的历史回合仍保留原来的错误和结果。

## 本次执行与交付核查

每个批次先核验登记，使用 `simulate` 或上述已记录的恢复程序，随后 `verify_rua_stage6.py --local "$raw" --bench "$base/RoboDojo" --inspect <批次> --replay --archive`。实际续跑目录按上文调整。初期分组的登记和核验后来合入同一启动程序。使用 `media_rua_stage6.py --local "$raw" --bench "$base/RoboDojo" --export "$raw/exports" --groups <批次>` 取得每组原片与原图，只允许新文件。生成表格时用 `--write`，随后去掉该选项复查。不要在缺原图或缺历史记录的情况下重写表格。

所有本轮改口语言诊断均已保存请求指纹与原回答。在独立环境中重发 6.20 的问题使用 `bash scripts/run_rua_timeline_probe.sh generate "$raw/location-run" location`。原输出和已保存的答复不可覆写。部署后初始化慢或数值差异都可能使重测的计时、答复与图像发生变化。

全量相机回放通过 28 组、5,062 份同步观测，包含有记录的未完成前缀。归档文件重新解压后，5,062 份三视角文件与原始文件、651 段录像与仿真器原片逐个字节相同。末组第一次归档在布局 4 的第 90、173 步遇到 ZIP 内部 CRC 错误，解出的像素文件与源文件一致，原文件各自校验通过。已单独保留异常副本，从原始文件重新打包，随后通过逐项校验与完整回放。异常目录不在交付包内，也没有重做仿真。

此前一次全量测试进程异常退出，一次旧逻辑的相机复验在 `rua_surface/motion.py` 的数值计算中报错。未能单独确认原因。复验时限制数值库线程，并对本机的各个复验子进程指定固定 CPU 核心。未改变系统设置或为通过测试修改原判定。两次外观停止原先被新测试假设为相同的轮廓表现，实测表明一个通过而另一个不通过，已纠正测试假设。以下是完整仓库本机验证方式，核心编号只适用于本机。

```sh
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 OPENCV_FOR_THREADS_NUM=1
taskset --cpu-list 24-27 "$python" -Bu -m unittest discover -s tests -p 'test_agent*.py' -v
taskset --cpu-list 18-21 "$python" -Bu scripts/review_rua_stage6.py --earlier "$earlier" --cameras "$raw/portable"
```

完整仓库最终运行 774 项测试并通过，其中第六阶段 63 项。所有 28 组完整重放通过。生成新的轻量复验包时，以下命令仅在输出不存在时使用。

```sh
python3 -BS scripts/bundle_rua_stage6.py "$raw/exports/agent-rua-stage6-review.zip"
(cd "$raw/exports" && sha256sum -c agent-rua-stage6-review.zip.sha256)
```

[复验包生成程序](../../../scripts/bundle_rua_stage6.py)只取检查所需代码、证据、示例媒体与少量历史记录，并把写入的内容逐个读回核对。已经存在时需换一个新文件名。2026-12-18 发布时补充了下载索引和复验说明，发布包重新生成，实验记录、判分、原片和图像未变。没有提交外部榜单或接入实体设备。
