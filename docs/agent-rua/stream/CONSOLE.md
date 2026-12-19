# 在本机试用 Agent-RUA 控制台

[新版操作台](../workbench/README.md)提供任务大厅、单双栏操作、三相机、浏览器 Python、手动接管、第六阶段回放与榜单对照。用现有仿真环境先运行 `python -B scripts/rua_board/prepare.py`，再运行 `python -B scripts/rua_console/console.py --workbench`，打开[本机 18749 页面](http://127.0.0.1:18749/)。不带此参数时沿用下述 18748 入口。

使用[仿真环境](../transfer/REPRODUCE.md)中的 Python、MuJoCo、EGL 和 OpenCV。进入 Git 根目录，手动版不需要模型。仿真进程只监听本机，退出时关闭该次启动的模型。只支持模拟工作台。没有远程控制、实机驱动、麦克风采集或网页访问外部模型的功能。

```bash
export SIM="$PWD/.runtime/transfer/venv/bin/python"
export MUJOCO_GL=egl PYOPENGL_PLATFORM=egl OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
"$SIM" -B scripts/rua_console/console.py
```

浏览器打开 [本机控制台](http://127.0.0.1:18748/)。同一端口一次启动一个控制台。关闭进程后可以换成下面任意一种方式。`--model` 会在启动时校验权重和推理服务，设置见[本机环境说明](../stage3_5090/REPRODUCE.md)和[两种模型](../transfer/REPRODUCE.md)。

```bash
"$SIM" -B scripts/rua_console/console.py --model 4b
"$SIM" -B scripts/rua_console/console.py --model 27b
```

- 俯视画面中，X+ 向右，Y+ 向上，Z+ 抬高。位置、角度和夹爪净开口来自当前仿真编码器。默认每次 15 毫米或 5 度。勾选微调后每次 5 毫米或 1 度。长按微调会重复提交有界的小步，松开、移出或失焦时停止发出新步。已经送出的单步仍可能完成。
- 左侧可以切换当前帧引用。落点与原托盘重叠时，标签会错开。字母在下一帧可能变化。图像覆盖层用于读图，关闭显示不改变模型输入。腕部图来自夹爪相机。
- 在模型模式下可输入「把橙色物块放进紫色托盘」。刚开始靠近时可补充「改成蓝色物块，托盘不变」。确认已经夹起并在高处搬运时，可输入「保持夹持，改放到黄色托盘」。输入法和文字传输不计入本地推理显示。这里接收的是完整的文字消息。
- 手动接管时撤销原模型控制。停止按钮或 Esc 会锁住当前姿态，夹持时保持闭合压力。重置会创建新仿真。手动按键直接控制末端，可能碰到桌面或其他物体。请勿将模拟设定值转发给硬件。
- 「落点已复核」表示所选物体的公开表面已在所选托盘附近出现。模型如果一开始选错，落点复核仍可能通过。实验的独立判分另查用户指定的物体、托盘、动作顺序和旁物。操作页上没有标准答案。

## 复验

在单独的测试会话里启动控制台，再从第二个终端执行下面命令。脚本会操作和重置该仿真，测试时不要同时手动输入。手动版去掉末尾的 `--model 4b`。

```bash
python3 -BS scripts/check_rua_console.py --model 4b
```

独立 HTTP 测试读取三路图像，逐轴点按，测微调、开合、停止保持和重置，再在模型模式下改口并在第二次搬运途中按停。另在浏览器里实测了 4B 中文输入、微调 X+、停止快捷键和恢复。界面显示的 Hz 是后端仿真采集速率，浏览器按约 50 毫秒一轮拉取最新画面，过载时可能跳帧。这里没有测 Skydive 对该页面的控制。
