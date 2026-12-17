# 本机执行条件与兼容实验

## 5.1 环境核验

[官方安装步骤](https://robodojo-benchmark.com/doc/usage/install-and-download/)指定的 Isaac Sim 5.1 已独立安装。Python 3.11.18、PyTorch 2.7.0+cu128、torchvision 0.22 和 cuRobo 的基础检查通过，CUDA 能识别 RTX 5090 的 sm_120。两种传输模式各通过 20 步模拟观测。Isaac Lab 元数据要求 Starlette 0.49.1，RoboDojo 的安装脚本指定 0.45.3。本次按后者安装，保留这项依赖冲突。

第一次启动发现缺少本地 Isaac Lab Contrib，补装同一源码版本后，在应用就绪之后、任何策略画面之前，渲染进程发生段错误。最小相机启动、单 GPU 模式与调试器下均复现，原生堆栈位于 `librtx.scenedb.plugin.so`。这是**启动失败**，没有可用于评估的 5.1 回合。参见 [RTX 5090 同类报告](https://github.com/isaac-sim/IsaacSim/issues/687)、[驱动 595.84 的报告](https://github.com/isaac-sim/IsaacLab/issues/6785) 和 [NVIDIA 维护者的说明](https://github.com/isaac-sim/IsaacSim/issues/619)。本机未更换驱动，未重启系统。以后若在经验证的环境复核 5.1，应新建协议和结果，按版本分别统计。

首次崩溃触发 Kit 默认的诊断转储发送尝试。本次停止了该进程，记录为 `UploadSuccessful=0`，无法排除部分诊断数据已经传出。后续启动关闭了崩溃报告、历史转储重传和系统核心转储。6.0.1 的启动检查读回 `/crashreporter/enabled=false` 和 `/crashreporter/skipOldDumpUpload=true`，任务启动还关闭匿名使用事件。设置见 [Carbonite 文档](https://docs.omniverse.nvidia.com/kit/docs/carbonite/latest/docs/CrashReporter.html) 和[启动脚本](../../../scripts/rua_dojo/sim6.sh)。本地评测没有上传视频、分数或提交榜单。

## 6.0.1 独立副本

使用本机已有、许可条件已确认的 Isaac Sim `6.0.1-rc.7+release.42383.32955d8d.gl` 的私有副本。对照的约束为保持同一评估器、XPolicyLab、任务源码、初态、原生成功判据、机器人、相机和 cuRobo。Kit、物理和渲染运行时不同，不能与参考环境等同。每个协议记录 `engine=compat-6.0.1`、源文件和运行环境摘要。RoboDojo 的原生成功指其本地任务代码给出的结果，未获外部认证。

从[环境说明](REPRODUCE.md)完成策略进程、基准仓库、依赖源码和资产准备。保留相同的许可与环境变量，使用新目录。下列命令只复制已安装的发行版，本次没有覆盖原目录。独立运行时包含内置 Python 3.12，安装扩展依赖时使用相同次版本对应的 wheel。

```bash
export RUA_EVAL_ROOT="$EVAL"
export RUA_COMPAT_ROOT="$DOJO/compat"
export SRC6="$HOME/Applications/isaac-sim-6.0.1"
export D6="$RUA_COMPAT_ROOT/isaac" S6PY="$RUA_COMPAT_ROOT/bin/python"
export TORCH_EXTENSIONS_DIR="$RUA_COMPAT_ROOT/torch_ext"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 NUMEXPR_MAX_THREADS=4
mkdir "$RUA_COMPAT_ROOT"
mkdir "$RUA_COMPAT_ROOT"/{old-entrypoints,bin,runtime}
rsync -a --exclude=/kit/data --exclude=/kit/logs --exclude=/kit/cache \
  --exclude=__pycache__ --exclude=/logs --exclude=/.vscode --exclude='/extsUser/*' \
  "$SRC6/" "$D6/"
for path in "$D6"/kit/python/lib/python3.12/site-packages/__editable__.isaaclab*.pth; do
  if test -f "$path"; then mv "$path" "$RUA_COMPAT_ROOT/old-entrypoints/"; fi
done
"$UV" pip install --python "$PWD/.venv-rpent/bin/python" --target "$RUA_COMPAT_ROOT/runtime" \
  --no-deps --require-hashes -r "$LOCK/standalone-extras.txt"
for exe in python python3; do ln -s "$PWD/scripts/rua_dojo/sim6.sh" "$RUA_COMPAT_ROOT/bin/$exe"; done
python3 -BS scripts/rua_dojo/compat6/prepare.py
"$S6PY" -B -c 'import isaaclab,cuda.bindings; print(isaaclab.__file__,isaaclab.__version__,cuda.bindings.__version__)'
```

本机 `.venv-rpent/bin/python` 是 3.12.16，作为选择 wheel 的参照。没有将 Kit 依赖装进该虚拟环境。`isaaclab.__version__` 应为 0.54.3，CUDA 绑定应为 12.9.11。兼容改动包括以下几项。

- 只在独立副本中停用已有 Isaac Lab 6.1.17 的可编辑导入。用锁定的 0.54.3 源码副本，保留 wxyz 四元数顺序。[准备程序](../../../scripts/rua_dojo/compat6/prepare.py)将两处旧的 USD 类型检查换为新版的 schema 名称与类型名。保留碰撞、摩擦和材料绑定流程。
- 重新导出运行时已有的 PhysX 接口，给张量接口提供兼容导入路径。旧 Lab 加载刚体时仍求值的两处软体类型名只用于注解。启动检查没有覆盖软体、粒子或流体任务。首次进入这些场景的结果在下方单列。
- 模拟进程优先加载基准所需的两个 `utils` 目录和 cuRobo 的 CUDA 绑定，使用 `isaacsim.exp.base.python.kit`。相机同步继续由原始评估器设置。记录中曾出现三角形网格、凸分解、材质编译和渲染预热警告，不能由完成一次任务推断整个引擎完全兼容。

## 一次本机复核

复用[单场景示例](REPRODUCE.md#单场景示例)，为这组实验使用新的 `K`。在登记与核验命令里将 `--sim-python "$KIT"` 改成 `--sim-python "$S6PY" --compat6`，评估脚本最后一个参数改成 `"$S6PY"`。其余参数不变。`--earlier 5` 表示最前面的 5 个开发布局仍然运行并单列。每轮使用新的结果目录，脚本用运行 ID 定位原始视频与评分。正常进程退出本身不足以证明回合已经跑完，核对 `_result.json`、缺失的布局、额外布局和策略记录对齐情况。

保留原始回合时可以用 `--inspect 名称 --replay` 在本机按相同的三路画面、公开关节状态与已存模型回复逐步复算动作。压缩归档包含输入指纹、模型回复、命令、公开状态和原生结果。离线检查使用 `python3 -BS scripts/verify_rua_dojo.py`。已在旧版本完成的试验以当时的源码摘要单列，不能用新的控制器替换掉失败。

## 布料初始化限制

在 `fold_clothes`、种子 0、布局 0 上，场景初始化时 `GarmentObject` 调用 `SingleClothPrim`，6.0.1 报告已移除粒子布料接口。评估器留下一个 `NotImplementedError` 和零分，客户端没有收到策略首帧。保留原始记录。覆盖表将这类无法与策略对齐的结果单列，原生零分和未能观测场景同时保留。为了保持原评估任务和物理语义，没有改用另一种衣服模型或替换基准的布料实现。

## 流体与第二台机械臂

`pour_liquid_into_cup` 和 `pour_by_language` 在种子 0 的布局 0 初始化流体材料时，`add_pbd_particle_material` 拒绝 `drag` 参数。官方评估器各留下一个 `TypeError` 和 0 分，客户端尚未拿到相机图。这两个初次结果均保留。

本机对照两版安装源码。5.1 在 `lift` 或 `drag` 为 `None` 时不设置对应属性，6.0.1 已去掉这两个形参。核对固定版本 300 个布局中的 600 份流体材料配置，两项全为 `None`。另行登记的[进程内适配](../../../scripts/rua_fluid/exts/rua.pbd/ruapbd/guard.py)在这种情况下省略空参数。任何非空值都报错，包括零。其余参数按原调用转交，退出时恢复原入口。这个实验不替换首测，也不能证明两个物理引擎等价。

另有两次启动在载入策略前退出，原生评估器都没有写出判分。第一次 `imitate_sorting_sequence` 缺少 `franka/robot_config.yml`，第二次 `play_tic_tac_toe` 缺少对方第一段运动。诊断后发现 `make_kong` 也依赖第二台机械臂。三项使用同一版官方资产中的 Franka 模型和各自的动作库，由原生环境加载。模型客户端仍然只收到画面、公开关节测量和指令。第一次没有判分的尝试不计成零分或一次额外策略回合。对应的材料检查见[覆盖清单](range/RESULTS.md)。

两次独立补测都收到了三路相机首帧，原生结果均为 **0/1**。27B 在 `pour_liquid_into_cup` 和 `pour_by_language` 中都选择放弃，分别用时 3.61 和 4.22 秒，没有发运动命令。这只验证材料接口可将这两个场景送到策略入口。未验证倒液体能力或接触后的流体动力学。

补测判分（本地 `range/fluid/summary.json`） · [布局指纹与空参数数量](range/fluid/materials.json) · [核对程序](../../../scripts/verify_rua_fluid.py)

在仓库根目录运行 `python3 -BS scripts/verify_rua_fluid.py`。程序会对比首次启动与补测的登记，核对唯一变化是进程内空参数适配，重算原生结果与动作数。加上 `--root "$ASROOT" --staged "$STAGED" --inventory "$INVENTORY"` 可从固定版本的本地资产、补充布局与原始清单重读每项参数。
