# Agent-RUA 第六阶段 · 持物时改口与执行反馈

[研究结论](RESULTS.md) · [逐局数据](episodes.csv) · [71 段示例和诊断图](GALLERY.md) · [复验方法](REPRODUCE.md) · [GitHub 发布页](https://github.com/T432-ux/agent/releases/tag/agent-rua-stage6-20261218)

本轮在单张 RTX 5090 上完成 28 组、217 局双臂仿真。主要问题是机器人已经夹住并移动物体时，能否接收新的文字要求、撤销旧命令并完成修改后的任务。[配对结果](clarified-pairs.csv)与[最后 30 个场景](clarified.csv)保留停止和未完成事件。不同版本和不同评分条件分开统计。

## 从哪里开始

- **只复算结果**可下载[轻量复验包](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/agent-rua-stage6-review.zip)和[校验文件](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/agent-rua-stage6-review.zip.sha256)，解压后按[复验说明](REPRODUCE.md)操作。包括代码、研究记录、示例以及必要的历史对照，无需下载模型。
- **只看原片**可按下表选择视频包。共 [651 段视频](video-index.csv)，约 0.35 GiB。每个有终局的回合包含头部、左腕和右腕三个视角，文件名中的成功标记对应模拟器的原始要求。改口后请查逐局数据的 `strict` 列。视频按模拟步播放，实际等待时间见[在手计时](held.csv)。
- **从像素重放**使用下表相机包，共 [5,062 组三视角快照](camera-index.csv)，即 15,186 张 RGB 图像，约 7.29 GiB。保留未完成片段与续跑目录。每组 JSON 索引包含两类媒体的文件名、大小和校验依据。
- 下载后可使用 [SHA256SUMS](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/SHA256SUMS) 校验单个或多个归档。保存原文件名。在下载目录运行 `sha256sum --ignore-missing -c SHA256SUMS` 可以只检查本地已有的项目。

下表按研究问题排列。每行是一批实验，可以单独下载。所有录像与相机画面均来自本机仿真。

## 物体已在手中

| 组别 | 观察重点 | 局数 | 录像 | 三视角快照 | 索引 |
|---|---|---:|---:|---:|---|
| `clarified-held` | 末组，20 个配对布局和 10 个新布局 | 30 | [47.7 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/clarified-held-27b-videos.zip) | [1,087.3 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/clarified-held-27b-cameras.zip) | [JSON](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/clarified-held-27b.json) |
| `crossing-held` | 同样的中英文要求，更换布局 | 20 | [27.9 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/crossing-held-27b-videos.zip) | [663.2 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/crossing-held-27b-cameras.zip) | [JSON](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/crossing-held-27b.json) |
| `transit-held` | 横移途中，改口后折返或继续 | 7 | [13.8 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/transit-held-27b-videos.zip) | [295.1 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/transit-held-27b-cameras.zip) | [JSON](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/transit-held-27b.json) |
| `revised-held` | 刚抬起，连续核对握持 | 14 | [23.6 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/revised-held-27b-videos.zip) | [519.5 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/revised-held-27b-cameras.zip) | [JSON](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/revised-held-27b.json) |
| `midcourse-held` | 刚抬起，多图判读对照 | 7 | [5.4 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/midcourse-held-27b-videos.zip) | [163.9 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/midcourse-held-27b-cameras.zip) | [JSON](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/midcourse-held-27b.json) |

## 接触前改口

| 组别 | 观察重点 | 局数 | 录像 | 三视角快照 | 索引 |
|---|---|---:|---:|---:|---|
| `guarded-interrupt` | 同步等待 | 6 | [9.6 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/guarded-interrupt-27b-videos.zip) | [177.7 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/guarded-interrupt-27b-cameras.zip) | [JSON](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/guarded-interrupt-27b.json) |
| `live-interrupt` | 推理时持续看图 | 6 | [10.5 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/live-interrupt-27b-videos.zip) | [1,067.5 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/live-interrupt-27b-cameras.zip) | [JSON](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/live-interrupt-27b.json) |
| `live-gpu` | 模型常驻显存，固定时间触发 | 6 | [7.0 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/live-gpu-27b-videos.zip) | [255.7 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/live-gpu-27b-cameras.zip) | [JSON](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/live-gpu-27b.json) |
| `rapid-frames` | 模型常驻显存，按新画面触发 | 6 | [9.0 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/rapid-frames-27b-videos.zip) | [327.8 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/rapid-frames-27b-cameras.zip) | [JSON](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/rapid-frames-27b.json) |

## 动作组合与指令约束

| 组别 | 观察重点 | 局数 | 录像 | 三视角快照 | 索引 |
|---|---|---:|---:|---:|---|
| `guarded-known` | 已见指令、低位换手与误报 | 10 | [25.6 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/guarded-known-27b-videos.zip) | [390.0 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/guarded-known-27b-cameras.zip) | [JSON](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/guarded-known-27b.json) |
| `steady-pair` | 复核完成条件 | 2 | [5.1 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/steady-pair-27b-videos.zip) | [77.9 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/steady-pair-27b-cameras.zip) | [JSON](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/steady-pair-27b.json) |
| `steady-fresh` | 新布局与拒绝检查 | 11 | [16.7 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/steady-fresh-27b-videos.zip) | [259.6 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/steady-fresh-27b-cameras.zip) | [JSON](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/steady-fresh-27b.json) |
| `sense-words` | 相同布局的指令对照 | 11 | [30.5 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/sense-words-27b-videos.zip) | [487.0 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/sense-words-27b-cameras.zip) | [JSON](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/sense-words-27b.json) |

## 日用品抓取

| 组别 | 观察重点 | 局数 | 录像 | 三视角快照 | 索引 |
|---|---|---:|---:|---:|---|
| `forms-pickup-dev` | 已见物品 | 2 | [1.8 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/forms-pickup-dev-27b-videos.zip) | [25.3 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/forms-pickup-dev-27b-cameras.zip) | [JSON](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/forms-pickup-dev-27b.json) |
| `forms-pickup-new` | 首批新物品 | 4 | [2.6 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/forms-pickup-new-27b-videos.zip) | [38.0 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/forms-pickup-new-27b-cameras.zip) | [JSON](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/forms-pickup-new-27b.json) |
| `sense-pickup` | 扩展取物样本 | 6 | [4.2 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/sense-pickup-27b-videos.zip) | [60.0 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/sense-pickup-27b-cameras.zip) | [JSON](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/sense-pickup-27b.json) |
| `margins-pickup` | 夹持宽度与指尖净空 | 8 | [5.4 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/margins-pickup-27b-videos.zip) | [82.4 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/margins-pickup-27b-cameras.zip) | [JSON](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/margins-pickup-27b.json) |

## 普通堆叠

| 组别 | 观察重点 | 局数 | 录像 | 三视角快照 | 索引 |
|---|---|---:|---:|---:|---|
| `forms-stack-dev` | 原始堆叠对照 | 3 | [3.9 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/forms-stack-dev-27b-videos.zip) | [61.3 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/forms-stack-dev-27b-cameras.zip) | [JSON](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/forms-stack-dev-27b.json) |
| `peers-stack` | 支撑与握持核对 | 6 | [9.2 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/peers-stack-27b-videos.zip) | [150.5 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/peers-stack-27b-cameras.zip) | [JSON](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/peers-stack-27b.json) |
| `sense-stack` | 夹持方向与复查 | 8 | [19.8 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/sense-stack-27b-videos.zip) | [326.3 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/sense-stack-27b-cameras.zip) | [JSON](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/sense-stack-27b.json) |

## 随机堆叠

| 组别 | 观察重点 | 局数 | 录像 | 三视角快照 | 索引 |
|---|---|---:|---:|---:|---|
| `forms-stack-new` | 种子 1，首次布局 | 3 | [2.6 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/forms-stack-new-27b-videos.zip) | [25.9 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/forms-stack-new-27b-cameras.zip) | [JSON](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/forms-stack-new-27b.json) |
| `sense-clutter` | 种子 1，杂物干扰 | 5 | [7.4 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/sense-clutter-27b-videos.zip) | [90.1 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/sense-clutter-27b-cameras.zip) | [JSON](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/sense-clutter-27b.json) |
| `peers-random` | 种子 2，首次布局 | 3 | [2.6 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/peers-random-27b-videos.zip) | [22.7 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/peers-random-27b-cameras.zip) | [JSON](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/peers-random-27b.json) |
| `sense-patterns` | 种子 2，纹理干扰 | 5 | [10.3 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/sense-patterns-27b-videos.zip) | [109.2 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/sense-patterns-27b-cameras.zip) | [JSON](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/sense-patterns-27b.json) |
| `margins-patterns` | 种子 2，双边检查 | 7 | [23.0 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/margins-patterns-27b-videos.zip) | [237.7 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/margins-patterns-27b-cameras.zip) | [JSON](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/margins-patterns-27b.json) |
| `margins-first` | 种子 0，首次布局 | 4 | [7.4 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/margins-first-27b-videos.zip) | [93.6 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/margins-first-27b-cameras.zip) | [JSON](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/margins-first-27b.json) |
| `precontact-clutter` | 种子 0，下探前检查 | 7 | [9.6 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/precontact-clutter-27b-videos.zip) | [117.6 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/precontact-clutter-27b-cameras.zip) | [JSON](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/precontact-clutter-27b.json) |
| `restored-clutter` | 种子 0，补齐公共材质 | 10 | [17.5 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/restored-clutter-27b-videos.zip) | [248.6 MiB](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/restored-clutter-27b-cameras.zip) | [JSON](https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/restored-clutter-27b.json) |
