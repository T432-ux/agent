# Agent-RUA 视频与图片

[实验进度](PROGRESS.md) · [第四阶段交接](HANDOFF_5090.md) · [下载补充媒体](https://github.com/T432-ux/agent/releases/tag/agent-rua-5090-media-20261217)

主分支有 16 段 MP4 和 46 张 PNG，覆盖动作执行、观察、纠错与失败案例。所有操作视频来自仿真。一个回合可能有多路录像或多个剪辑版本，成功率以[实验报告](PROGRESS.md)中对应组的判分为准。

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
