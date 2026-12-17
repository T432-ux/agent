# LIBERO-Spatial 的空间识别与碗沿抓取

评测环境、权重服务、相机方向及 BDDL 文件来源见[单件搬运](../transfer/REPRODUCE.md)。同一套 Panda 仿真、20 Hz、448 像素方图、标准初态，最多 300 步。命令均在仓库根目录执行。`server` 指向对应模型已验证的本机 `server.json`，`H` 指向新建的工作目录。源码、权重、仿真器版本和相机参数绑定在每份清单中。

## 输入与动作

[圆边检测](../../../scripts/rua_rim/rings.py)从当前 RGB-D 观测测量开口、内部高度和半径。相同视角的标签图提供给模型。`image` 仅用图和语言，`metric` 另给每个候选相对桌面中心的横纵位置、开口高度、内底高度和半径。两个模式都只允许一次模型请求，上限六个输出 token。选择待搬物和接收面各一个字母，拒绝时用 X。两个模式共享相同几何执行器，所以这里比较的是在**选择时**显式提供测量值的作用。图像组的执行仍然使用深度。

[控制器](../../../scripts/rua_rim/cycle.py)在模型推理期间保持夹爪并推进仿真。收到答案后再次成像，按几何重新找回候选，检查支撑平面变化，选夹取边缘并执行。使用关节、夹爪和相机反馈判断是否夹住、是否有足够提升、到达时是否仍有物体。放开后重测原位置和接收区域。同时允许执行器拒绝。传给模型和控制器的观测不含评分器用的对象名、真实位姿和目标谓词。

[独立评分](../../../scripts/verify_rua_rim.py)保留最后一步的原生判据、最后十步持续成功、230 步内曾经成功三种量。严格成功要求最后十拍都通过、指定物抬高超过 45 毫米、策略确认交付，且没有其他物体相对稳定初态移动超过 15 毫米。接收物的运动另列。错误确认只统计策略报告成功但末步原生判据失败。边缘被夹起与目标身份正确是两件事。延迟分开记录模型请求、首次下发动作和整个回合。首轮测量、回读和路径计算会增加动作等待时间。

## 复核

```bash
python3 -BS scripts/verify_rua_rim.py
"$SIM" -B scripts/verify_rua_rim.py --libero-source "$LIBERO_SOURCE" --simulate
```

第一条复算记录与判据，可以单独指定 `--libero-source "$LIBERO_SOURCE"` 核对原始任务。第二条在本地仿真重新施加存档命令、重建模型请求和重测结果，略去新的模型推理。`--simulate` 后可列出需要重放的批次。

## 新采集

每项任务的状态 0 用于开发，1 至 4 用于首次对照。完成两个部署的开发后才登记首批保留组。状态 5 至 49 另行登记，按每组五个状态分批执行，不追溯修改原对照。`mode` 取 `image` 或 `metric`，`model` 取 `4b` 或 `27b`。以下开发和保留命令分别执行四种组合，登记命令共用一次。额外 450 个状态的命令给出 27B 测量组的例子。

```bash
script=scripts/rua_rim/vessels.py
"$SIM" -B "$script" --model "$model" --mode "$mode" --split dev \
    --out "$H/$mode-dev-$model-a" --server "$server"
"$SIM" -B "$script" --register 27b 4b --split new --out "$H/protocol-new-base.json"
"$SIM" -B "$script" --model "$model" --mode "$mode" --split new \
    --prior "$H/$mode-dev-$model-a" --lock "$H/protocol-new-base.json" \
    --out "$H/$mode-new-$model-a" --server "$server"
"$SIM" -B "$script" --register 27b --mode metric --split more \
    --out "$H/protocol-more-base.json"
"$SIM" -B "$script" --model 27b --mode metric --split more \
    --prior "$H/metric-dev-27b-a" --lock "$H/protocol-more-base.json" \
    --out "$H/full-a" --server "$server"
```

按归档清单（本地 `study.json`）的字段为新目录生成自己的清单，重新计算登记文件的规范 JSON 哈希。`--report` 指向新报告目录，`--pack-root` 指向原始目录。重放和采集都要保留失败记录，不能用后来的成功覆盖早先记录。`--resume` 会核对既有完整回合，保留未完成段。
