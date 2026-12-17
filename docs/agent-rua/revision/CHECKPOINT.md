# 在单卡上比较公开的 Fast-RUA 权重

这组试验要回答一个窄问题。同一个观测、相同工具和相同解码预算下，把通用的 Qwen3.8-27B 改为面向机器人操作做过后训练的同系列模型，能否减少误选和误执行？

[Fast-RUA-27B-RL 的模型卡](https://huggingface.co/Haodong082399/Fast-RUA-27B-RL/tree/5b1079a212feeb20c649c516d46acc64227d5a44)说明它从 SFT 版本出发，在 LIBERO 上做了 44 次 GRPO 更新。因此，本文的 LIBERO 结果不能作为该模型从未接触过此环境的证据。两种 27B 都使用本地 Agent-RUA 的感知、动作语法、相机和控制器。论文原有的工具调用格式、推理服务和训练代码没有迁入。即便模型家族相同，量化权重的来源和转换过程仍有差异。比较对象是两个实际部署的系统。

为降低混杂，两个 27B 都使用 llama.cpp b13171 和 CUDA 12.8、Q4_K_M 主模型、F16 投影器、同一组服务器参数、端口、请求标识和视觉预算。`fast` 和 `27b` 是实验记录中的部署名。两者互斥。实际进程、加载参数、权重、投影器和服务二进制均由[启动器](../../../scripts/rua_revision/checkpoint.py)核对。4B 对照沿用 Qwen3-VL，模型架构、量化、视觉编码、推理耗时也改变了，不能单独归因于参数量。

## 复核下载与转换

从 Git 根目录执行。复用[第三阶段的服务二进制](../stage3_5090/REPRODUCE.md)和[迁移实验的解释器](../transfer/REPRODUCE.md)。权重、工具链与模型服务都放在被忽略的 `.runtime` 内。新机器需要为原权重、BF16 临时文件、最终模型和投影器留出空间。已存在的模型目录应先做只读核验。以下下载和转换命令只用于空目录。

```bash
export UV="$PWD/.tools/bootstrap/bin/uv"
export G1="$PWD/.venv/bin/python"
export dir="$PWD/.runtime/fast-rua" src="$PWD/.runtime/llama.cpp"
export record="$PWD/docs/agent-rua/revision"
mkdir -p "$dir/hf" "$src"
curl -fL https://codeload.github.com/ggml-org/llama.cpp/tar.gz/refs/tags/b13171 \
    -o .runtime/llama-b13171.tar.gz
echo '87436fb8d5c089eb4949cb6cc5374108dfb30617b9f57cf4f886295cc4133499  .runtime/llama-b13171.tar.gz' | sha256sum -c -
tar -xzf .runtime/llama-b13171.tar.gz --strip-components=1 -C "$src"
"$UV" venv "$dir/converter" --python 3.12.16
"$UV" pip install --python "$dir/converter/bin/python" --no-deps \
    --extra-index-url https://download.pytorch.org/whl/cpu -r "$record/converter.txt"
"$UV" pip check --python "$dir/converter/bin/python"
"$dir/converter/bin/hf" download Haodong082399/Fast-RUA-27B-RL \
    --revision 5b1079a212feeb20c649c516d46acc64227d5a44 --local-dir "$dir/hf" \
    --include '*.safetensors' '*.json' 'chat_template.jinja' 'README.md'
```

本机按块续传后校验了两个完整分片。重新下载允许换传输方式，以[固定版本与输入哈希](../../../scripts/rua_revision/checkpoint.py)为准。已核对配置的 `mtp_num_hidden_layers=0`，索引中也没有 MTP 层。直接使用转换器的默认推测头路径会报错。旧版 transformers 对该分词器的支持也不完整。本机单独使用 transformers 5.10.4，核对 `Qwen3_5Tokenizer` 后再显式传入 `--no-mtp`。预检报告主模型 755 个张量，投影器 334 个张量。

```bash
export HF_HUB_OFFLINE=1
"$dir/converter/bin/python" -B "$src/convert_hf_to_gguf.py" "$dir/hf" \
  --no-mtp --outtype bf16 --dry-run --outfile "$dir/unused-text.gguf"
"$dir/converter/bin/python" -B "$src/convert_hf_to_gguf.py" "$dir/hf" \
  --mmproj --outtype f16 --dry-run --outfile "$dir/unused-image.gguf"
python3 -BS scripts/quantize_rua_checkpoint.py --manifest "$dir/rebuilt.json"
python3 -BS scripts/quantize_rua_checkpoint.py --audit --manifest "$dir/rebuilt.json"
cmp "$dir/rebuilt.json" "$record/weights.json"
```

本机第一次在磁盘上写 BF16 到约 14.5 GB 时进程收到 SIGTERM。重启时为主模型中间文件单独指定了空目录 `--intermediate /dev/shm/rua-$USER-fast`。随后一次在 28.6 GB 时中断。两份残片都没有有效回执，保存日志、大小和哈希后清理。最后一次从完整源分片重做转换，生成 53,808,277,024 字节的 BF16，SHA-256 为 `e198467dbd62ebba842736759c5401780d22a3198827966cde3844edba9e3f01`。写完投影器、量化成品与[文件清单](weights.json)后释放内存盘的中间文件。`--audit` 已独立复算转换工具、源文件、两个分片和两个成品的指纹。使用内存盘时要预留至少 54 GB 可用容量和其余进程所需内存。

[转换脚本](../../../scripts/quantize_rua_checkpoint.py)先检查源归档、二进制、分片和 MTP 配置，再写入转换依赖、转换源码指纹和逐阶段回执。中间结果必须与回执相符。新环境的包版本、工具或输出发生变化都值得单独记录。不要用新的文件覆盖仓库里的参考值来通过检查。对已经安装的本机版本，以下第一条命令只校验，不下载或改写模型。第二条在空记录目录启动服务。用完后在同一终端停止。

```bash
python3 -BS scripts/quantize_rua_checkpoint.py --audit
"$G1" -B scripts/rua_revision/checkpoint.py --out "$PWD/runs/fast-local/service"
```

各实验的正式复核使用采集时的模型记录。不重放推理的复核只能检查请求、记录、控制、物理和评分是否相符，无法证明另一次在线推理会逐字生成相同输出。
