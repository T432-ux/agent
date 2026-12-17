# 看着轮廓把物体推到指定位置和朝向

[双路回放](example/alignment.mp4) · 回放参数（本地 `example/alignment.json`） · [运行前登记](protocol.json) · 逐局指标（本地 `summary.json`） · 指令与实测轨迹（本地 `contacts.jsonl.xz`） · [核对程序](../../../scripts/verify_rua_slide.py)

## 能力问题

部分桌面操作要求物体沿着桌面移动并旋转。只按中心偏差反复推，能把位置对得很准，但可能转反。这里检查能否从新帧中估算剩余转角，找到更合适的接触位置。用独立 MuJoCo 环境做实验，指定使用推移工具。没有语言模型选工具、语言改口、多物体遮挡或真实手臂。这些成绩与 RoboDojo、LIBERO 分开。

开发形状 2 种，各 5 个场景。新组另用 4 种轮廓，各 8 个场景，初始相对转角从 0° 到 155° 不等。随机改变位置、初始朝向、颜色、厚度、密度、表面和手指摩擦。每个场景四种策略，顺序轮换，物理初态与首次 RGB-D 观测一致。登记锁定了两组条件、源代码及依赖。新组是同一个生成器下的新轮廓，只能说明这一族场景的表现。

| 新组策略 | 末端物理通过 | 通过且报告完成 | 推移次数中位数 | 位置偏差中位数 | 方向偏差中位数 |
|---|---:|---:|---:|---:|---:|
| 朝中心推一次 | 1/32 | 1/32 | 1 | 28.30 mm | 72.63° |
| 每次重看，继续朝中心推 | 1/32 | 1/32 | 4.5 | 0.79 mm | 84.01° |
| 根据轮廓预测接触效果，只推一次 | 2/32 | 1/32 | 1 | 21.89 mm | 28.58° |
| 每次重看，重新预测接触效果 | 32/32 | 32/32 | 3 | 2.01 mm | 1.89° |

开发组四个条件按表中顺序严格通过 0、0、0、10 局。新组四种策略都没有完成误报。第四种在 89 次推移中计算候选接触，局部预测用时中位数 142 ms，P95 为 214 ms。最坏位置偏差 5.57 mm，方向偏差 5.44°，物体中心最高上升 0.58 mm 以内。这个实现会在规划时暂停仿真，20 Hz 是模拟控制频率，不能作为连续视频推理或端到端实时控制的频率。

## 模型能看到什么

- [测量程序](../../../scripts/rua_slide/geometry.py)读取已标定的正上方 RGB-D。画面里有一件彩色、平顶、直角轮廓的物体和一个同形深色目标。首次测量目标，后续用保存的目标和当前物体轮廓估算平移与转角。目标预设为固定不动。多件同类物体、初始遮挡、反光、圆弧和移动的目标未验证。
- [接触预测](../../../scripts/rua_slide/plan.py)用轮廓拼出近似形状，在单独的简化物理环境试推。该环境使用自行假设的材质、简化接触面和时间步。不能访问被测场景的物体编号、真值位姿、尺寸、摩擦、密度或判分。
- [控制器](../../../scripts/rua_slide/policy.py)按关节读数与限速指令落到侧面推移，再退开重测。可重测条件最多推 5 次。总预算为 420 个 50 ms 控制步，每步 25 个物理子步。仅在图像测得误差不超过 5.5 mm 且转角不超过 0.102 弧度时报告对齐。
- [独立验收](../../../scripts/verify_rua_slide.py)要求最后 6 帧都在 8 mm、8° 内，物体平放、夹爪张开并回到初始位置。每个物理子步检查中心抬高不超过 10 mm。另列工具是否报告完成。录像为新组 `new-steps-7` 的真实指令和动力学重放，偏差数值只给观察者。右侧结束后保持末帧等左侧结束，最后共同停留 2 秒。

## 核验与复现

在仓库根目录，用标准库检查源文件、轨迹、动作顺序、速度、停止、抬高和验收。仿真复现还要在与登记相同的依赖版本和图形后端上逐帧核对。已对开发和新组全部 168 条轨迹重算指令与物理状态，计时除外。

```bash
python3 -BS scripts/verify_rua_slide.py
python3 -BS tests/test_agent_slide_audit.py
export SIM="$PWD/.runtime/transfer/venv/bin/python"
export PYTHONPATH="$PWD/scripts:$PWD/scripts/rua_slide:$PWD/scripts/rua_stream"
export __EGL_VENDOR_LIBRARY_FILENAMES=/usr/share/glvnd/egl_vendor.d/50_mesa.json
export MUJOCO_EGL_DEVICE_ID=2  # 这台机器上 Mesa 软渲染设备的编号
export MUJOCO_GL=egl PYOPENGL_PLATFORM=egl LIBGL_ALWAYS_SOFTWARE=true
export GALLIUM_DRIVER=llvmpipe LP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
"$SIM" -B scripts/verify_rua_slide.py --simulate
d="$(mktemp -d)"
"$SIM" -B scripts/rua_slide_video.py --out "$d/replay"
```

重做新一轮时，写入空目录并另存登记。新一轮的开发样本与新组是公开固定的。

```bash
f=scripts/rua_slide/experiment.py
"$SIM" -B "$f" --register --out "$d/protocol-a.json"
for split in dev new
do
    "$SIM" -B "$f" --out "$d/$split-a" --protocol "$d/protocol-a.json" --split "$split"
done
python3 -BS scripts/verify_rua_slide.py --report "$d/report" --pack-root "$d"
```

[单台斜视 RGB 相机与主动让出视野](oblique/RESULTS.md)考察去掉深度输入、改用斜视相机后，能否准确估计接触位置。

[连续复查和撤回旧动作](moving/RESULTS.md)实测规划途中和下压前零件发生位移或旋转时的决策、延迟与最终物理结果。
