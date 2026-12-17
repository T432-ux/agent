# 独立环境与模型复验

使用 Linux、Bash 和 Git 根目录。模拟端为 Panda 加 OSC_POSE，推理服务只绑定本机。模型与桌面环境分离。流水线不向外部发送相机帧。先读[研究设计](../stream/DESIGN.md)、[锁定的配对条件](protocol.json)与[运行结果](RESULTS.md)。

## 原始证据

```bash
python3 -BS scripts/verify_rua_transfer.py
python3 -BS scripts/verify_rua_stream.py
```

仅需标准库。校验压缩包、冻结版本、任务清单、命令和结果，重算每条得分。历史代码演进后可以加 `--records-only` 校验历史记录，避免将老成绩归到新工作树。重新渲染还需要下面的环境。两种校验都不会启动推理服务。

## 独立仿真环境

下列安装步骤只需在没有该目录的新副本上执行。用的是[官方固定提交](https://github.com/Lifelong-Robot-Learning/LIBERO/tree/8f1084e3132a39270c3a13ebe37270a43ece2a01)的 BDDL、资产和打包初态。没有下载训练示范、策略或人工标签。`torch` 只在 CPU 端读取初态，启用 `weights_only` 和有限的 NumPy 类型。EGL 渲染与 llama.cpp 推理在本机 GPU 上运行。

```bash
export LIBERO_WORK="$PWD/.runtime/transfer"
export LIBERO_SOURCE="$LIBERO_WORK/LIBERO"
export LIBERO_CONFIG_PATH="$LIBERO_WORK/config"
export SIM="$LIBERO_WORK/venv/bin/python"
mkdir -p "$LIBERO_CONFIG_PATH" "$LIBERO_WORK/datasets"
git clone https://github.com/Lifelong-Robot-Learning/LIBERO.git "$LIBERO_SOURCE"
git -C "$LIBERO_SOURCE" checkout --detach 8f1084e3132a39270c3a13ebe37270a43ece2a01
uv venv --python 3.10.22 "$LIBERO_WORK/venv"
uv pip install --python "$SIM" --extra-index-url https://download.pytorch.org/whl/cpu \
  --index-strategy unsafe-best-match -r docs/agent-rua/transfer/environment.txt
uv pip check --python "$SIM"
"$SIM" -B - <<'PY'
import json, os
from pathlib import Path
data = Path(os.environ["LIBERO_SOURCE"]) / "libero/libero"
config = dict(benchmark_root=data, bddl_files=data/"bddl_files", init_states=data/"init_files",
              assets=data/"assets", datasets=Path(os.environ["LIBERO_WORK"])/"datasets")
with (Path(os.environ["LIBERO_CONFIG_PATH"])/"config.yaml").open("x") as f:
    json.dump({k:str(v) for k,v in config.items()}, f, indent=2)
PY
```

已有本机环境时只需设变量。在其它终端也执行这段。RPent 用[单独的 Python 3.12 环境](../stage3_5090/REPRODUCE.md)。其余仿真用[这份 63 项版本表](environment.txt)。

```bash
export LIBERO_WORK="$PWD/.runtime/transfer"
export LIBERO_SOURCE="$LIBERO_WORK/LIBERO"
export LIBERO_CONFIG_PATH="$LIBERO_WORK/config" NUMBA_CACHE_DIR="$LIBERO_WORK/numba"
export SIM="$LIBERO_WORK/venv/bin/python"
export PYTHONPATH="$LIBERO_SOURCE:$PWD/src:$PWD/scripts/rua_transfer"
export MUJOCO_GL=egl PYOPENGL_PLATFORM=egl PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 NUMBA_NUM_THREADS=2
export PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION=python
```

## 逐步重放

```bash
"$SIM" -B scripts/verify_rua_transfer.py --libero-source "$LIBERO_SOURCE" \
  --simulate paired-4b paired-27b
"$SIM" -B scripts/verify_rua_stream.py --simulate live-reserve-4b-v3 live-reserve-27b-v3
"$SIM" -B scripts/register_rua_stream.py docs/agent-rua/stream/protocol.json --check
```

从同一初始状态应用已记录的 7 维控制，核对关节与末端、物体位置、原生谓词、每次相机 RGB-D 指纹。逐帧哈希可能随显卡、驱动或渲染器改变。迁移脚本的 `--no-image-check` 可单独定位物理分歧，不能代表图像复验通过。流式实验还会从像素重建发给模型的图像、测量、指令和请求字节。它保留响应记录，不会让模型重复采样。原始完整图片未打包进仓库。

## 重新推理

仅在本机启动一个服务。`4b` 沿用[第三阶段环境](../stage3_5090/REPRODUCE.md)。`27b` 需要在 `.runtime/qwen38/` 放置[固定版本](https://huggingface.co/bartowski/Qwen3.8-27B-GGUF/tree/87410e7b9a5c21e6ca70c0c9cc5237de909fe621)的 `Qwen3.8-27B-Q4_K_M.gguf` 和 `mmproj-Qwen3.8-27B-f16.gguf`。用 [serve_models.py](../../../scripts/rua_transfer/serve_models.py)核对权重、服务程序和实际进程参数。两个模型均使用 b13171、8192 上下文、一个槽位、温度 0、种子 42，关闭长思考。不要把并行占卡的时延与单独运行比较。

```bash
set -euo pipefail
M=4b
R=$(mktemp -d "$PWD/runs/rua-retest.XXXXXXXX")
echo "$R"
port=18746
if [[ "$M" == 27b ]]; then port=18747; fi
.venv/bin/python -B scripts/rua_transfer/serve_models.py --model "$M" \
  --out "$R/service" > "$R/service.log" 2>&1 &
pid=$!
trap 'kill -TERM "$pid" 2>/dev/null || true' EXIT
until curl -fsS --noproxy '*' "http://127.0.0.1:$port/health" >/dev/null 2>&1
do
  kill -0 "$pid"
  sleep 1
done
server="$R/service/server.json"
for split in development paired objects layouts
do
  freeze=()
  if [[ "$split" != development ]]; then freeze=(--freeze-from "$R/development"); fi
  "$SIM" -B scripts/rua_transfer/run.py --split "$split" --out "$R/$split" \
    --server "$server" --model "$M" "${freeze[@]}"
done
kill -TERM "$pid"
wait "$pid" || true
trap - EXIT
```

换另一模型时从新目录开始。`development` 为 LIBERO-90 的 4 个已知开发任务。`paired` 比较全部 10 个 LIBERO-Object 任务的官方第 4、5、6 号初态。第 0 号和第 1 至 3 号初态已用于前期对照。这里任何重跑都属于回归。原记录用独立批次、独立冷启动。每组另外保存了当时的脚本副本供打包验证。

## 复验流式对照

复用上述服务启动与关闭命令，把中间的循环替换为下段。每种条件先做开发，再比对冻结版本。实际计时批次为每个目录重新启动服务。`register_rua_stream.py` 在收集保留集前生成条件表。已有锁不要覆盖。报告只采用完整批次，不把中途退出当作成功。

```bash
for arm in live last pair turn paused json
do
  case "$arm" in
    live) opts=() ;;
    last|pair) opts=(--memory "$arm" --families history) ;;
    turn) opts=(--delivery turn --families redirect displace cancel stop carry) ;;
    paused) opts=(--clock paused --families static inflight displace) ;;
    json) opts=(--syntax json) ;;
  esac
  for split in development reserve extension
  do
    freeze=()
    if [[ "$split" != development ]]; then freeze=(--freeze-from "$R/$arm-development"); fi
    "$SIM" -B scripts/rua_stream/trial.py --out "$R/$arm-$split" --model "$M" \
      --server "$server" --split "$split" "${opts[@]}" "${freeze[@]}"
  done
done
```

试用页面用[控制台说明](../stream/CONSOLE.md)。自动实验以模型完整回复与模拟器执行记录为准，页面不是评测打分入口。
