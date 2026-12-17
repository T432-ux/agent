# 已经转过，松手后开关保持了吗

[设计和分母](PLAN.md) · 开发清单（本地 `pilot.json`） · 评估清单（本地 `test.json`） · 逐局结果（本地 `summary.json`） · 原始证据（本地 `episodes.jsonl.xz`）

## 固定图像与指令，改变接触轨迹

两个 27B 在开启和关闭两题上都给出了 49/49 条可执行的旋转动作。4B 每题拒绝 1 次。其余动作都与 27B 相同。若同一初态上不同模型选了同一动作，仅运行一组配对轨迹。共 98 个评估初态、294 个实际旋转过程和 6 个拒绝过程。每个控制条件都初始化一个独立环境。只把返回后连续 20 步原生成功且无其他物体偏移超过 15 毫米的任务算通过。

| 预定任务与模型 | 直接 | 分段 | 保持后再松手 |
|---|---:|---:|---:|
| 开启，通用 27B | 49/49 | 49/49 | 49/49 |
| 开启，Fast-RUA | 49/49 | 49/49 | 49/49 |
| 开启，通用 4B | 48/49 | 48/49 | 48/49 |
| 关闭，通用 27B | 15/49 | 18/49 | 19/49 |
| 关闭，Fast-RUA | 15/49 | 18/49 | 19/49 |
| 关闭，通用 4B | 14/49 | 18/49 | 19/49 |

关闭时，通用 27B 的 49 个动作都完成了接触、松手和撤回。三种方式各有 35 局曾触发原生成功。其中有 20、17、16 局后来又变成失败。所有模型在这两题上均无超出阈值的其他物体移动。只看最后一步时，表中计数不变。

与直接旋转相比，分段旋转有 6 次转好、3 次回退，双侧精确 p = 0.508。多保持 8 步有 8 次转好、4 次回退，p = 0.388。三组有运动时的总步数中位数为 197、207、207。无法据此认定延迟松手有稳定优势。

## 接着核对什么

在两条开发例中，延迟松手与分段转动都保持成功，原先的关闭方式最终未通过。[按跟踪偏差补转](load/RESULTS.md)和[从深度图重估转轴](axis/RESULTS.md)沿用这 98 个初态，按已知问题的诊断计。两项都保留原始结果，并分别记录撤回失败。[松手后复测并补转](reseat/RESULTS.md)将关闭时持续通过从 15/49 提至 41/49，[提前重看与几何预测](early/RESULTS.md)进一步分离了新画面的作用，开启时跳过第二次接触，关闭时缩短了操作。

## 复核

在仓库根目录按[物理仿真环境](../transfer/REPRODUCE.md)配置 Python。对应的初始图像和深度由 CPU 软件渲染获得，需要相同的 Mesa 设备。轻量复核只需标准库。完整重放重建画面、模型请求和动作，不再请求模型。

```bash
python3 -BS scripts/verify_rua_settle.py
export __EGL_VENDOR_LIBRARY_FILENAMES=/usr/share/glvnd/egl_vendor.d/50_mesa.json
export LIBGL_ALWAYS_SOFTWARE=true GALLIUM_DRIVER=llvmpipe LP_NUM_THREADS=1
export MUJOCO_EGL_DEVICE_ID=2
"$SIM" -B scripts/verify_rua_settle.py --libero-source "$LIBERO_SOURCE" --simulate
```

[采集工具](../../../scripts/rua_settle/panel.py)依次执行 `--stage register`、`capture`、每个模型的 `ask` 和 `run`。每次指定 `--root "$raw/$split" --split "$split"`，两个分组为 `pilot` 与 `test`。询问时另给 `--model "$model" --server "$server"`，分别对应 `27b`、`4b`、`fast` 的[本地服务](../revision/CHECKPOINT.md)。在新位置生成自有档案时使用 `python3 -BS scripts/verify_rua_settle.py --pack-root "$raw" --report "$out" --libero-source "$LIBERO_SOURCE"`。
