# Agent-RUA 视频与图片

## 第六阶段的持物改口和恢复

[第六阶段发布页](https://github.com/T432-ux/agent/releases/tag/agent-rua-stage6-20261218) · [按批次下载完整录像和相机快照](stage6/README.md) · [轻量复验包](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/agent-rua-stage6-review.zip)

[示例页](stage6/GALLERY.md)保留 71 段原片和 135 张无损观察图。先看[半途返回](stage6/media/transit-return-head.mp4)、[交换完成后只按一次](stage6/media/first-swap-end.mp4)、[同色物体干扰](stage6/media/first-overlap-wrist.mp4)和[右手低位退出后左手接替](stage6/media/recovery-head.mp4)。画面按模拟步播放，真实等待见[末组计时](stage6/clarified.csv)。

[651 段完整录像](stage6/video-index.csv)与[5,062 组三视角相机快照](stage6/camera-index.csv)已按 28 个批次分包发布，不含模型权重。完备性检查与单独复验见[第六阶段复验](stage6/REPRODUCE.md)。以下发布链接仅对应历史阶段。

## 历史媒体

[第五阶段结果](stage5/RESULTS.md) · [历史实验进度](PROGRESS.md) · [交接](HANDOFF_5090.md) · [下载第四阶段补充媒体](https://github.com/T432-ux/agent/releases/tag/agent-rua-5090-media-20261217)

第四阶段发布时主分支有 16 段 MP4 和 46 张 PNG。以下第五阶段录像单列，未收入此前的发布包。所有操作视频来自仿真。一个回合可能有多路录像，成功率以对应组的实验报告为准。

## 第五阶段的原始仿真录像

本页收录 28 段示例录像。[下载全部 300 段原始录像](https://github.com/T432-ux/agent/releases/download/agent-rua-stage5-20261217/stage5-videos.zip)包括这些示例的原片，覆盖 100 局的头部、左腕、右腕三个同步视角。可用[录像索引](stage5/stage5-video-index.csv)按批次和布局查找。文件名的成功或失败表示原生任务判分。改指令、保护检查与改口是否成功请看索引的 `passed` 列。

同组录像每秒 25 帧，可按帧对照。视频反映仿真步数，同步等待模型的时间见[实测计时](stage5/RESULTS.md)。[文件校验值](stage5/media/SHA256SUMS)可用于核对原始文件。

| 内容 | 视频 | 观察重点 |
|---|---|---|
| 独立复述首测 | [头部](stage5/media/readback-head.mp4) · [右腕](stage5/media/readback-right_wrist.mp4) | 按键后缺回弹证据，主动停止 |
| 首次完成交换 | [头部](stage5/media/compose-head.mp4) · [右腕](stage5/media/compose-right_wrist.mp4) | 观察被夹爪挡住，撤手再看 |
| 同一已见布局 | [误报完成](stage5/media/anchor-false-head.mp4) · [新版完成](stage5/media/turns-corrected-head.mp4) | 最后一个方块是否离开临时位置 |
| 新布局完整交换 | [头部](stage5/media/turns-new-head.mp4) · [左腕](stage5/media/turns-new-left_wrist.mp4) · [右腕](stage5/media/turns-new-right_wrist.mp4) | 三次搬放和三次确认 |
| 证据不足 | [落点偏离](stage5/media/turns-stop-head.mp4) · [垫位识别丢失](stage5/media/turns-rim-stop-head.mp4) | 两种不同的停止原因 |
| 更换用户要求 | [最后只按一次](stage5/media/final-only-head.mp4) · [不该按却按了](stage5/media/unwanted-press-head.mp4) | 两条原题都判失败，第一条满足用户新要求，第二条不满足 |
| 明确禁止按键 | [左块先搬，全程不按](stage5/media/no-press-head.mp4) · [中文只搬左块](stage5/media/chinese-left-head.mp4) | 按原布局和新要求检查多余动作 |
| 更换说法 | [左块先搬](stage5/media/left-first-head.mp4) · [右块先搬](stage5/media/right-first-head.mp4) | 两局对操作顺序和按键的要求不同 |
| 偏放复查 | [原路径](stage5/media/shifted-head.mp4) · [右腕](stage5/media/shifted-right_wrist.mp4) · [换手后完成](stage5/media/upright-head.mp4) · [左腕](stage5/media/upright-left_wrist.mp4) | 同一布局原先停在第一步，改选手臂后完成。详见[位置记录](stage5/placement.csv) |
| 推理时换要求 | [只搬右块](stage5/media/pending-right-head.mp4) · [中文交换，最后按一次](stage5/media/pending-chinese-head.mp4) | 两条新要求都完成，原任务未完成。改口的实际等待时间见[并发记录](stage5/interruptions.csv) |
| 提前终止旧复核 | [右块偏放](stage5/media/recall-offset-head.mp4) · [中文交换完成](stage5/media/recall-final-head.mp4) | 与上一行同样的两条要求。省去过期推理后，第二条仍完成，第一条退化 |
| 跨任务 | [木雕拾取](stage5/media/pickup-complete-head.mp4) · [读卡按键](stage5/media/press-number-head.mp4) · [三块叠放](stage5/media/stack-complete-head.mp4) | 同一控制器选择不同工具的成功样本 |

### 第五阶段诊断图与相机快照

以下 9 张 PNG 与相机快照中的像素逐张匹配。数字是策略收到观测的步号。见[截图校验值](stage5/frames/SHA256SUMS)。

| 场景 | 头部相机 | 右腕相机 |
|---|---|---|
| 首测按键后遮挡，布局 0 | [112](stage5/frames/readback-swap-27b-0-112-head.png) · [150](stage5/frames/readback-swap-27b-0-150-head.png) · [155](stage5/frames/readback-swap-27b-0-155-head.png) | [139](stage5/frames/readback-swap-27b-0-139-right_wrist.png) · [150](stage5/frames/readback-swap-27b-0-150-right_wrist.png) · [155](stage5/frames/readback-swap-27b-0-155-right_wrist.png) |
| 组合操作第三次确认后，布局 1 | [532](stage5/frames/compose-new-27b-1-532-head.png) | — |
| 新布局 2 缺少左垫轮廓 | [363](stage5/frames/turns-new-27b-2-363-head.png) · [367](stage5/frames/turns-new-27b-2-367-head.png) | — |

[第五阶段发布页](https://github.com/T432-ux/agent/releases/tag/agent-rua-stage5-20261217)提供 16 个可单独解压的相机包，共 2,223 组三视角快照、6,669 张 RGB 图像。每组是一个原始 NPZ 文件。完整图像约 3.26 GiB，可先用[相机索引](stage5/stage5-camera-index.csv)选择分包。仅复算结果和浏览示例时，下载[轻量复验包](https://github.com/T432-ux/agent/releases/download/agent-rua-stage5-20261217/agent-rua-stage5-review.zip)即可。详见[下载与复验说明](stage5/REPRODUCE.md)。

## 边观察边操作

| 视频 | 时长 | 观察重点 |
| --- | ---: | --- |
| [LIBERO 把放错的物体移回目标位置](unified/inspector/revisit/example/recovery.mp4) | 17.9 秒 | [独立复核与二次操作](unified/inspector/revisit/RESULTS.md) |
| [双臂靠近途中收到新指令](dojo/dialog/example/correction.mp4) | 28.6 秒 | [目标变更前后的三路相机画面](dojo/dialog/RESULTS.md) |
| [手臂遮挡目标后重新观察](dojo/example/occlusion.mp4) | 17.7 秒 | [同布局的执行反馈对照](dojo/PAIRED.md) |
| [听到改口时物体又移动了一次](relative/echo/example/order.mp4) | 15.8 秒 | [首尾帧与连续跟踪](relative/echo/RESULTS.md) |
| [参照物移动后重新对齐](relative/example/alignment.mp4) | 23.9 秒 | [重新测量参照物](relative/RESULTS.md) |
| [中文语音更改放置目标](voice/example/redirect.mp4) | 10.9 秒 | [目标从原托盘切换到黄色托盘](voice/RESULTS.md) |
| [听错颜色后误报成功](voice/example/mistake.mp4) | 10.4 秒 | [文字识别、目标选择和最终判分](voice/RESULTS.md) |

## 接触与放置

| 视频 | 时长 | 观察重点 |
| --- | ---: | --- |
| [双臂交接](dojo/surface/example/transfer.mp4) | 27.0 秒 | [定位、举起与放置](dojo/surface/RESULTS.md) |
| [从两个视点观察并抓取塑料铲](dojo/survey/example/shovel.mp4) | 16.0 秒 | [头部和腕部相机的夹点估计](dojo/survey/RESULTS.md) |
| [读取数字并逐次按键](dojo/tap/example/count.mp4) | 23.4 秒 | [按下、回弹和计数](dojo/tap/RESULTS.md) |
| [推移中调整方向](dojo/glide/example/turn.mp4) | 24.9 秒 | [重新观察与转向](dojo/glide/RESULTS.md) |
| [桌面推移与对齐](slide/example/alignment.mp4) | 20.2 秒 | [比较位置和朝向](slide/RESULTS.md) |
| [LIBERO 酒架放置对照](unified/desk/incline/example/rack.mp4) | 14.4 秒 | [区分高平面和斜面](unified/desk/incline/PLAN.md) |

同一段 RoboDojo 叠积木操作可切换查看[头部](dojo/example/episode_0000000_cam_head_success.mp4)、[左腕](dojo/example/episode_0000000_cam_left_wrist_success.mp4)和[右腕](dojo/example/episode_0000000_cam_right_wrist_success.mp4)三个视角，每段 8.5 秒。见[双臂实验](dojo/RESULTS.md)。

## 图像与控制界面

[![模拟控制界面中的俯视图、腕视图和六轴按键](stream/pad-demo.png)](screen/RESULTS.md)

- [屏幕控制实验](screen/RESULTS.md)与[本机模拟控制台](stream/CONSOLE.md)展示按键、夹爪和中断操作。
- [LIBERO 工具面板](unified/desk/examples/)和[候选物体图卡](unified/desk/cue/cards/)保留模型选择前看到的画面。
- [遮挡与指代](dojo/rebind/tiles.png)、[布局转换](dojo/layout/example.png)、[数字按键](dojo/tap/example/037.png)和[运动顺序](relative/echo/example/motion.png)可单独查看。

## 补充媒体

[GitHub Release](https://github.com/T432-ux/agent/releases/tag/agent-rua-5090-media-20261217) 另有 2,463 段视频与 4,658 张图片。每个 ZIP 都可独立解压。同一文件按内容去重，保留原画质。

| 文件组 | 内容 | 数量 |
| --- | --- | ---: |
| `robodojo-01.zip` 至 `robodojo-11.zip` | 按任务与控制器整理，头部、左腕和右腕为一组 | 820 组，共 2,460 段 |
| `edits-01.zip` | 其他剪辑版本 | 3 段 |
| `libero-01.zip` 至 `libero-05.zip` | 不同操作阶段的观察画面 | 2,888 张 |
| `control-01.zip` | 控制界面与可选操作 | 608 张 |
| `g1-01.zip` | G1 模拟桌面和标注图 | 445 张 |
| `examples-01.zip` 和 `examples-02.zip` | 候选物体、相机视角、接触和语音交互 | 717 张 |

完整下载后可在下载目录使用 `sha256sum -c SHA256SUMS` 检查这 21 个压缩包。[媒体校验清单](SHA256SUMS)也随代码提供。上游资料的获取方法见 [LIBERO 环境](transfer/REPRODUCE.md)和 [RoboDojo 腕部图像来源](wrist/REPRODUCE.md)。

## 精简运行记录

[下载精简记录包](https://github.com/T432-ux/agent/releases/download/agent-rua-5090-media-20261217/agent-rua-records.zip)（306.1 MiB） · [SHA-256 校验值](RECORDS.sha256)

记录包包含 383 份档案文件，解压后按原路径放在 `docs/agent-rua/` 中。文档里标为“本地”的路径相对于该文档所在目录。另有 6 份文件放在 `runs/agent-rua-pending/` 中，分别对应 27B 参照物实验的测试组、迁移组和 4B 语音单位实验的保留组。这三组已保存采集结果，但停止时尚未完成独立物理复核，未计入主报告。

建议在本次发布对应的全新检出目录中还原。将 ZIP 放在仓库根目录，依次执行以下命令。解压时保留本地已有文件，校验不通过时先检查版本和文件是否匹配。

```bash
sha256sum -c docs/agent-rua/RECORDS.sha256 &&
  unzip -n agent-rua-records.zip
python3 -BS scripts/report_rua_progress.py
python3 -BS scripts/plan_rua_500.py
python3 -BS scripts/verify_rua_dojo.py --report docs/agent-rua/sample500/dojo
```

这三条 Python 命令分别核验已归档的主组进度、抽样方案和最后完成的 8 局。无需启动模型或仿真。完整物理重放仍可能需要额外的相机原图、上游数据集和仿真环境。

## 离线检查

仅拉取主分支即可得到实验计划、环境依赖说明、数据清单和权重校验值。未整理的原始工作目录、服务日志和模型权重不随本次更新分发。旧版交接材料按原提交保留。

以下命令在仓库根目录执行。第一条仅用 Python 标准库核对公开材料的清单，第二条使用[项目测试环境](stage3_5090/REPRODUCE.md)检查角色判断、图像工具和材料登记。均无需模型服务或硬件。

```bash
python3 -BS scripts/verify_rua_materials.py
PYTHONPATH=src:integrations/RPent .venv/bin/python -B -m pytest -q \
  tests/test_agent_roles.py tests/test_agent_visual.py \
  tests/test_agent_dojo_coverage.py tests/test_agent_dojo_inventory.py \
  tests/test_agent_rua_materials.py tests/test_agent_readback.py
```

历史实验的完整复算和部分审计测试另需本地档案。核验 RPent 时需按[仓库安装说明](../../README.md)配置根目录 Python 环境和天机模块链接。
