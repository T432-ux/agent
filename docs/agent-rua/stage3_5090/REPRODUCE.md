# 第三阶段在 RTX 5090 上的复现

使用 Linux 和 Bash，从含 `AGENTS.md` 的 Git 根目录执行。全部命令指向模拟后端。实机、USB、机器人网络和外部模型 API 均不需要。以[实测批次](RESULTS.md)和[逐批记录](MEASUREMENTS.md)为准。

## 先读证据

```bash
python3 -B -S scripts/verify_rua_stage3.py
```

此命令只使用标准库，校验压缩包、版本和已有运行中的模型请求、工具、命令与评分，不调用模型。初始交接版本 `2a5e768f79e932d347ee896ee88a20407f0adbdb` 在修改前通过 `python3 -B -S scripts/verify_rua_handoff.py`，核对了 62 个来源、27 个用例和 17 项输出。旧脚本的工作树指纹不应覆盖新的策略和实验。要核对原指纹请在该提交的独立副本里执行。

## 本机配置

| 组件 | 已核对内容 |
|---|---|
| 主机 | Ubuntu 24.04.3，Linux 7.0.0-31，RTX 5090，32607 MiB，计算能力 12.0，驱动 595.84 |
| 推理 | [llama.cpp b13171 的 CUDA 12.8 Linux 发行包](https://github.com/ggml-org/llama.cpp/releases/download/b13171/llama-b13171-bin-ubuntu-cuda-12.8-x64.tar.gz)，提交 `88405c1af`，压缩包 SHA-256 为 `cf3216ad10c759152cefae78fd99ed06c3463a0fbe0ca90d03acf237cf666742` |
| 运行库 | 可执行文件和同目录的共享库放在 `.runtime/server/`，运行时另用 `/usr/local/cuda-12.8/lib64`。机器默认 nvcc 12.0 不能说明加载的是哪个 CUDA 运行库 |
| 模型 | [Qwen3-VL-4B-Instruct-GGUF 固定版本](https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct-GGUF/tree/1cd86afb9a95c410a6038ab3b40d8b578c892266)，Q4_K_M 及 Q8_0 投影，放在 `.runtime/qwen3vl/`。文件名、SHA-256、共享库和原始参数见 [server.json](environment/server.json) |
| 隔离环境 | uv 0.13.12，G1 为 [Python 3.10.22](environment/g1.txt)，RPent 为 [Python 3.12.16](environment/rpent.txt)。[带 flywheel 的测试环境](environment/rpent-ci.txt)只用于扩展测试，额外包含 CPU 版 torch 和 pyarrow 19.0.1 |

在新副本中可按下面的版本表安装。已配置的工作区跳过创建步骤，直接 `uv pip check`。代码由仓库导入，不将本机 SDK 安装进模拟环境。

```bash
D=docs/agent-rua/stage3_5090/environment
uv venv --python 3.10.22 .venv
uv pip install --python .venv/bin/python -r "$D/g1.txt"
uv venv --python 3.12.16 .venv-rpent
uv pip install --python .venv-rpent/bin/python -r "$D/rpent.txt"
uv pip check --python .venv/bin/python
uv pip check --python .venv-rpent/bin/python
```

## 重新推理

下列命令创建全新目录。目录不可复用。若 `/dev/shm` 空间不足，可将输出放在 `runs` 下，并把磁盘开销与先前内存盘时延分开。服务日志记录实际加载的设备和分层。`serve.py` 通过 exec 启动，退出时只结束本次启动的进程。

```bash
set -euo pipefail
G1="$PWD/.venv/bin/python"
RP="$PWD/.venv-rpent/bin/python"
D=scripts/rua_stage3
R=$(mktemp -d /dev/shm/agent-rua.XXXXXXXX)
echo "$R"
export PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
export PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION=python TMPDIR="$R"
"$G1" -B "$D/preflight.py" --out "$R/preflight.json"
"$G1" -B "$D/serve.py" --out "$R/server" > "$R/server.log" 2>&1 &
pid=$!
trap 'kill -TERM "$pid" 2>/dev/null || true' EXIT
until curl -fsS --noproxy '*' http://127.0.0.1:18746/health >/dev/null 2>&1
do
  kill -0 "$pid"
  sleep 1
done
"$RP" -B "$D/regression.py" --server "$R/server/server.json" --out "$R/static" --executor "$G1"
for split in development controls holdout challenge
do
  freeze=()
  case "$split" in
    holdout|challenge) freeze=(--freeze-from "$R/development") ;;
  esac
  "$RP" -B "$D/recovery.py" --split "$split" --out "$R/$split" \
    --server "$R/server/server.json" --preflight "$R/preflight.json" \
    --executor "$G1" "${freeze[@]}"
  "$G1" -B "$D/audit_recovery.py" "$R/$split" --save
done
kill -TERM "$pid"
wait "$pid" || true
trap - EXIT
```

运行后把实验目录复制到持久存储。`preflight` 用私有真值检查布局、分支与传感器，不能计入模型得分。`regression` 先核对原三物体组和 46 条旧任务。`recovery` 固定代码、推理服务、生成器、随机种子和预算。这里对四个分组的再次推理都属于回归。旧版本首次运行的原始证据仍在回放包中。温度为零也可能有微小差别，尤其是时延。

## 软件验证与数据依赖

```bash
.venv/bin/python -B -m pytest -q tests/test_agent*.py tests/test_g1_measure*.py
.venv/bin/python -B tests/run_simulated_io.py
(
  cd integrations/RPent
  ../../.venv-rpent/bin/python -B -m pytest -q \
    tests/unit_tests/rpent/planner/test_http_mcp_server.py \
    tests/unit_tests/robots/g1 tests/unit_tests/rpent/{planner,cli,evaluation,tools}
)
```

历史数据没有随项目移交。原始工作区的全量 `tests` 曾有 82 个失败和 15 个错误，均涉及本机外部数据和 [12 组旧记录](environment/recordings.txt)，初始提交同样缺少这 97 项。在独立副本链接原记录和数据后，该轮 387 个测试、278 个子测试通过。扩展 RPent 校验在单独副本按该项目测试说明链接 Gento，1531 通过，7 跳过。不要在第三阶段的通过率中计入这些软件测试。
