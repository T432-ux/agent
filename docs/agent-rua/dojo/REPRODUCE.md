# 在独立环境复核 RoboDojo 仿真

在 Agent-RUA 的 Git 根目录执行。使用 Linux x86_64、RTX 5090、CUDA 工具包 12.8 和驱动 595.84。保留原有 Isaac Sim 6.0.1。以下只涉及本地模拟。策略进程使用[已有 Panda 实验的解释器](../transfer/REPRODUCE.md)，独立的 Python 3.11.18 解释器只给模拟器使用。无需接入真实机械臂。参考[官方环境指南](https://robodojo-benchmark.com/doc/usage/install-and-download/)和 [NVIDIA 的 5.1 安装说明](https://docs.isaacsim.omniverse.nvidia.com/5.1.0/installation/install_python.html)。

在这台 5090 上，5.1 在渲染初始化时崩溃。当前可用的本机回合另走 [6.0.1 兼容路径](COMPATIBILITY.md)，该文件同时记录了驱动限制、诊断转储发送尝试和版本差异。下文的 5.1 命令用于保留参考安装方式，未取得 5.1 任务成绩。

### 代码与许可

本次安装前用户已明确阅读并接受 NVIDIA Omniverse 许可并授权本地仿真。下面的命令没有默认替其他使用者接受协议。仅在操作人已同意协议后，按 NVIDIA 说明在当前进程设置 `OMNI_KIT_ACCEPT_EULA=YES`。保留官方评测器和任务判据，未调用自动代答许可的安装脚本。

```bash
export DOJO="$PWD/.runtime/robodojo-sim"
export EVAL="$DOJO/RoboDojo" ASROOT="$DOJO/assets"
export KIT="$DOJO/venv/bin/python" SIM="$PWD/.runtime/transfer/venv/bin/python"
export G1="$PWD/.venv/bin/python" UV="$PWD/.tools/bootstrap/bin/uv"
export LOCK="$PWD/docs/agent-rua/dojo"
export K="$PWD/runs/dojo-local"
mkdir -p "$K" "$ASROOT" "$DOJO/wheels"
export UV_PYTHON_INSTALL_DIR="$DOJO/python" CUDA_HOME=/usr/local/cuda-12.8
export PATH="$CUDA_HOME/bin:$PATH" LD_LIBRARY_PATH="$CUDA_HOME/lib64"
export TORCH_EXTENSIONS_DIR="$DOJO/torch_ext" HF_HOME="$DOJO/hub"
export PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1
export OMNI_CRASHREPORTER_ENABLED=0 OMNI_CRASHREPORTER_SKIPOLDDUMPUPLOAD=1
export OMNI_CRASHREPORTER_URL="" OMNI_CRASHREPORTER_PRESERVEDUMP=0
unset PYTHONPATH
git clone --no-checkout https://github.com/RoboDojo-Benchmark/RoboDojo.git "$EVAL"
git -C "$EVAL" checkout --detach 1c1755931445fa74c4ccf3a6dcd240fc9bf2f85e
git -C "$EVAL" submodule update --init XPolicyLab third_party/IsaacLab third_party/curobo
ln -s "$PWD/scripts/rua_dojo/AgentRUA" "$EVAL/XPolicyLab/policy/AgentRUA"
```

下面的[登记工具](../../../scripts/rua_dojo/protocol.py)逐仓检查 HEAD 和工作树改动。若只想下载用到的文件，可用 Git 稀疏检出。本机的 XPolicyLab 固定在 `e17e8b0934d193374a1aa16d90c9f0c64ca46d2e`，使用 `client_server`、`utils`、`policy/demo_policy`、`policy/AgentRUA` 和 `.agents/skills`。Isaac Lab 固定在 `afca7b09d60d8beb9c1cb28b43066499940b969b`，取 `apps` 和以下六个源码包。cuRobo 固定在 `d17b54ce32cba095c0b000c4c58777075d11de0e`，取 `curobo/_src` 和 `curobo/content/configs`。完整子模块也可用，版本以登记检查为准。

### 独立安装

本机分批下载了 25 个 NVIDIA 5.1.0.0 发行包，校验后从本机 wheel 目录安装。下载失败时可断点续传，必须以完整文件的 SHA-256 与 [sim.txt](sim.txt) 一致为准。下列命令用相同 URL 和摘要直接安装。其他依赖由固定的 Python 包和子模块提供。将不同索引分开以免装入另一组 CUDA 库。

```bash
"$UV" venv --python 3.11.18 --seed "$DOJO/venv"
"$UV" pip install --python "$KIT" --no-deps pip==26.3.1
"$UV" pip install --python "$KIT" --no-deps --require-hashes \
  --index-url https://download.pytorch.org/whl/cu128 -r "$LOCK/torch.txt"
"$UV" pip install --python "$KIT" --no-deps --require-hashes -r "$LOCK/sim.txt"
"$UV" pip install --python "$KIT" --no-deps --require-hashes -r "$LOCK/python.txt"
"$UV" pip install --python "$KIT" --no-deps --require-hashes \
  --index-url https://pypi.nvidia.com -r "$LOCK/cuda.txt"
(
  cd "$EVAL"
  args=()
  for p in isaaclab isaaclab_assets isaaclab_contrib isaaclab_tasks isaaclab_rl isaaclab_mimic; do
    args+=(-e "third_party/IsaacLab/source/$p")
  done
  MAX_JOBS=6 TORCH_CUDA_ARCH_LIST=12.0 "$UV" pip install --offline \
    --python "$KIT" --no-deps --no-build-isolation "${args[@]}" -e 'third_party/curobo[cu12]'
)
"$UV" pip install --python "$SIM" --target "$DOJO/client" --no-deps \
  websockets==15.0.1 msgpack==1.1.2 msgpack-numpy==0.4.8 \
  pydantic==2.12.5 pydantic-core==2.41.5 annotated-types==0.8.0 \
  typing-extensions==4.16.0 typing-inspection==0.4.5
"$UV" pip check --python "$KIT"
```

初次环境检查共有 305 包。第一次启动时发现稀疏检出遗漏了 Isaac Lab 子模块里由资产包依赖的 `isaaclab_contrib`。Kit 拒绝了远端同名的 0.3.0。补齐同一 Git 提交中的 `source/isaaclab_contrib` 并安装 0.0.2 后，共有 306 包。未更改 Kit 的信任配置。最后一条命令会报告一处冲突。固定版本的 Isaac Lab 元数据要求 Starlette 0.49.1。RoboDojo 的 [install.sh](https://github.com/RoboDojo-Benchmark/RoboDojo/blob/1c1755931445fa74c4ccf3a6dcd240fc9bf2f85e/scripts/install.sh) 把 Starlette 固定在 0.45.3。本机遵循后者，FastAPI 为 0.115.7。这里的测试使用 WebSocket 回环，未单独验证外部 HTTP 服务。不要据此认定所有包都满足上游元数据。

### 资产与预检

```bash
layouts=(stack_blocks_by_language:55 stack_blocks:55 stack_bowls:20 general_pickup:12 \
  push_T:6 align_blocks:6 cover_blocks:6 put_bottles_into_dustbin:6)
python3 -BS scripts/rua_dojo/fetch_assets.py --root "$ASROOT" \
  --inventory "$K/inventory.json" --seed 0 --jobs 8 --lock "$K/download.json" "${layouts[@]}"
python3 -BS scripts/rua_dojo/fetch_assets.py --root "$ASROOT" \
  --inventory "$K/inventory.json" --seed 0 --jobs 8 --lock "$K/offline.json" --offline "${layouts[@]}"
cmp "$K/download.json" "$K/offline.json"
cmp "$K/offline.json" "$LOCK/assets.json"
ln -s "$ASROOT/Assets" "$EVAL/Assets"
(cd "$EVAL" && python3 -BS utils/update_embodiment_config_path.py)
bash -n scripts/rua_dojo/AgentRUA/eval.sh
"$SIM" -m py_compile scripts/rua_dojo/AgentRUA/{model,deploy}.py
```

[资产清单](assets.json)固定 [Hugging Face 数据集版本](https://huggingface.co/datasets/RoboDojo-Benchmark/RoboDojo/tree/7289160159f99f9a65d3dc56921b053e14676326)，记录 166 个种子 0 的初始布局和 577 个依赖文件。这只是本机可供调用的子集。配置工具从模板生成本机路径。策略不接收资产清单、场景布局、物体状态或任务名。请先完成[适配器的两次调试](../../../scripts/rua_dojo/AgentRUA/README.md)。调试不产生分数。

### 单场景示例

```bash
export RUA_EVAL_ROOT="$EVAL" RUA_RUN="$K/pilot" RUA_SERVER="$K/service/server.json"
export EVAL_ENV_TYPE=sim EVAL_NUM=1 ROBODOJO_MAX_BASH_RETRIES=1
reg=(--bench "$EVAL" --assets "$LOCK/assets.json" --model 4b --task stack_blocks_by_language \
     --count 1 --earlier 1 --seed 0 --sim-python "$KIT" --policy-python "$SIM" --out "$K/pilot-protocol.json")
python3 -BS scripts/rua_dojo/protocol.py "${reg[@]}"
"$G1" -B scripts/rua_transfer/serve_models.py --model 4b --out "$K/service"
```

最后一条在前台占用终端。保持服务运行。在另一个继承上述变量的终端使用下列命令，结束后在第一个终端用 Ctrl+C 关闭本次模型服务。

```bash
bash scripts/rua_dojo/AgentRUA/eval.sh RoboDojo stack_blocks_by_language 4b arx_x5 joint 0 0 0 "$SIM" "$KIT"
cp "$K/pilot-protocol.json" "$RUA_RUN/protocol.json"
python3 -BS scripts/rua_dojo/protocol.py "${reg[@]}" --verify
"$SIM" -B scripts/verify_rua_dojo.py --bench "$EVAL" --local-root "$K" --inspect pilot --replay
```

单场景示例将全部布局标为开发。评测更多场景时，每次使用新的服务和结果目录，同时修改 `--count` 和 `EVAL_NUM`。`--earlier` 标记已经看过的前缀。协议记录实际可见的任务文件、环境和版本。原生判据由 RoboDojo 计算。`--replay` 在本机读取原始 RGB 数组和公开状态，按已保存的模型回复重建决策，不重新打分物理场景。
