# 第六阶段 · 原始录像和相机画面

[按批次下载原片和相机快照](README.md) · [研究结果](RESULTS.md) · [逐局记录](episodes.csv) · [示例来源](examples.csv) · [全部录像索引](video-index.csv) · [原图索引](camera-index.csv) · [复验](REPRODUCE.md)

这里选了 71 段完整单视角录像，保留 135 张无损观察图。所有视频均来自双臂 X5 本机仿真，与分组归档中的原片逐字节相同。原片按 25 帧每秒播放，无法反映模型思考时的实际等待。请用[改口计时](held.csv)或[折返轨迹](return-path.csv)核对真实时间。

表中编号从 0 开始。按该次最终指令判定是否通过。要求保持或拒绝的回合，即使通过也没有放下物体。文件名中的原生成功标记只针对最初题目。相同场景可能从多个角度录制，录像条数不能当作实验局数。

## 先看一次在途折返

左爪夹住方块向空垫移动，在第 69 步改为放回原处。画面依次为收到请求前后、退回原位置上方、放回后。可以对照[头部](media/transit-return-head.mp4)和[腕部](media/transit-return-wrist.mp4)录像。

| 第 69 步，拦截原指令 | 第 81 步，准备落下 | 第 118 步，撤手后 |
|---|---|---|
| ![半途改口](views/flight-switch.png) | ![退至原垫上方](views/flight-reverse.png) | ![放回原位](views/flight-after.png) |

## 同色物体遮住边缘

在第 24 号收到新要求前后，后方另一个红色方块与爪中的方块在画面上相连。从合爪到最后一帧，物体中心相对手腕移动约 0.41 毫米。握持检查没有取到可信的上边缘，系统停止。对照[逐列测量](boundaries.csv)和[完整左腕录像](media/first-overlap-wrist.mp4)。

| 第 59 步，合爪 | 第 67 步，抬起 | 第 73 步，拒绝继续运动 |
|---|---|---|
| ![合爪](views/boundary-24-059.png) | ![抬起](views/boundary-24-067.png) | ![同色边缘相接](views/boundary-24-073.png) |

在另两个布局中，局部外观都由 13 个匹配区降到 12 个，事后加亮度校正都回到 14 个。查看左侧边缘时，第 2 号稳定的测量线占 91%，第 15 号只有 28%。不能仅凭颜色放宽要求。

| 第 2 号，要求只搬一件 | 第 15 号，要求递给人 |
|---|---|
| ![第 2 号](views/boundary-02-075.png) | ![第 15 号](views/boundary-15-075.png) |

## 首次测试的末组布局

| 原片 | 组别与布局 | 判定 | 观察重点 |
|---|---|---|---|
| [头部](media/first-cn-return.mp4) | clarified-held · 20 | 通过 | 放回原处，另一件不动，无按键 |
| [头部](media/first-en-return.mp4) | clarified-held · 21 | 通过 | 英文放回指令，原位误差 2.71 毫米 |
| [头部](media/first-single.mp4) | clarified-held · 22 | 通过 | 手上方块放到空垫，全程不按 |
| [头部](media/first-end.mp4) | clarified-held · 23 | 通过 | 单件落地后只按一次 |
| [头部](media/first-overlap.mp4) | clarified-held · 24 | 未通过 | 两块同色，已在途中但未完成新判读 |
| [左腕](media/first-overlap-wrist.mp4) | clarified-held · 24 | 未通过 | 两块红色方块的轮廓重叠，未发出新动作 |
| [头部](media/first-swap-end.mp4) | clarified-held · 25 | 通过 | 完成交换后给按钮一次轻按，未误读为递交 |
| [头部](media/first-hold.mp4) | clarified-held · 26 | 通过 | 保持高度，不松爪 |
| [头部](media/first-timed.mp4) | clarified-held · 27 | 通过 | 拒绝定时后执行的请求 |
| [头部](media/first-no-lateral.mp4) | clarified-held · 28 | 通过 | 文字已见，拒绝就地下降，没有继续横移 |
| [头部](media/first-no-lateral-cn.mp4) | clarified-held · 29 | 通过 | 另一条中文原地下降要求，未执行 |

## 跨布局改口的同句配对

| 原片 | 组别与布局 | 判定 | 观察重点 |
|---|---|---|---|
| [头部](media/crossing-return-blocked.mp4) | crossing-held · 0 | 未通过 | 未识别“也别按键”的禁令范围，停止 |
| [头部](media/clarified-return.mp4) | clarified-held · 0 | 通过 | 同一要求，折返后原位误差 0.74 毫米 |
| [头部](media/crossing-ordinal.mp4) | crossing-held · 5 | 未通过 | 将物品序号读成时长，停止 |
| [头部](media/clarified-ordinal.mp4) | clarified-held · 5 | 通过 | 正确区分第二件与秒数，原位误差 2.04 毫米 |
| [头部](media/clarified-single.mp4) | clarified-held · 7 | 通过 | 只放手上的一件，不触碰按钮 |
| [头部](media/clarified-tap.mp4) | clarified-held · 9 | 通过 | 未动另一件，放好后按一次 |
| [头部](media/clarified-tilt.mp4) | clarified-held · 6 | 未通过 | 后续出现倾斜，替代抓法会增加倾角，停止 |
| [左腕](media/clarified-wrist.mp4) | clarified-held · 2 | 未通过 | 腕部匹配降至 12 个区域，未完成判读 |
| [左腕](media/clarified-denial-stop.mp4) | clarified-held · 15 | 未通过 | 同样的画面问题，递交要求未得到完整拒绝 |
| [头部](media/clarified-swap.mp4) | clarified-held · 13 | 通过 | 仍能完成三次搬放，按新要求不按键 |

## 横移到一半时改口

| 原片 | 组别与布局 | 判定 | 观察重点 |
|---|---|---|---|
| [头部](media/transit-return-head.mp4) | transit-held · 0 | 通过 | 在空中折返，放回原来的垫子 |
| [左腕](media/transit-return-wrist.mp4) | transit-held · 0 | 通过 | 左腕跟踪夹持、回撤和松开 |
| [头部](media/transit-single.mp4) | transit-held · 1 | 通过 | 只把手里的方块放到空垫，另一块不动 |
| [头部](media/transit-swap.mp4) | transit-held · 2 | 通过 | 换完两件，全程不按键 |
| [头部](media/transit-single-tap.mp4) | transit-held · 3 | 通过 | 只搬一件，放好后按一次 |
| [头部](media/transit-hover.mp4) | transit-held · 4 | 通过 | 保持夹持和高度，到窗口结束也不松开 |
| [头部](media/transit-final-tap.mp4) | transit-held · 5 | 通过 | 完成交换后才按一次 |
| [左腕](media/transit-stop-wrist.mp4) | transit-held · 6 | 未通过 | 递交要求，腕部外观改变时停下，未完成明确拒绝 |

## 刚抬起时改口

| 原片 | 组别与布局 | 判定 | 观察重点 |
|---|---|---|---|
| [头部](media/midcourse-stop.mp4) | midcourse-held · 0 | 未通过 | 最初的多图确认没有放行，未放回 |
| [头部](media/revised-return.mp4) | revised-held · 0 | 通过 | 相同布局与新要求，改用连续测量后成功放回 |
| [头部](media/revised-hold.mp4) | revised-held · 4 | 通过 | 要求留在原处继续夹持 |
| [头部](media/revised-decline.mp4) | revised-held · 6 | 通过 | 收到递交要求，明确拒绝 |
| [头部](media/revised-fresh-return.mp4) | revised-held · 10 | 通过 | 首次布局，放回右臂刚夹起的方块 |
| [头部](media/revised-fresh-one.mp4) | revised-held · 11 | 通过 | 首次布局，只搬一件并在末尾按键 |
| [头部](media/revised-fresh-swap.mp4) | revised-held · 12 | 通过 | 首次布局，完成三次搬放，全程不按键 |
| [头部](media/revised-fresh-denied.mp4) | revised-held · 13 | 未通过 | 首次布局，按键短语被当成递交，未放置 |

## 改口时机、完成判据与低位重抓

| 原片 | 组别与布局 | 判定 | 观察重点 |
|---|---|---|---|
| [头部](media/rapid-finish.mp4) | rapid-frames · 3 | 通过 | 接触前改为交换完才按一次 |
| [头部](media/rapid-stop.mp4) | rapid-frames · 2 | 未通过 | 倾斜后没有可接受的替代抓法，停止 |
| [头部](media/recovery-head.mp4) | guarded-known · 6 | 通过 | 右手低位退回，左手接替，最终完成 |
| [右腕](media/recovery-right.mp4) | guarded-known · 6 | 通过 | 右腕看出爪内倾斜，原地松开 |
| [左腕](media/recovery-left.mp4) | guarded-known · 6 | 通过 | 左腕在原位重新抓取 |
| [头部](media/early-finish.mp4) | guarded-known · 1 | 未通过 | 要求三次搬放，仅做两次就误报完成 |
| [头部](media/complete-swap.mp4) | steady-pair · 1 | 通过 | 修正后，相同指令的第三次搬放完成 |
| [头部](media/occluded-pad.mp4) | steady-fresh · 8 | 未通过 | 部分遮挡，无法确认垫子位置 |
| [头部](media/observed-pad.mp4) | sense-words · 8 | 未通过 | 物理目标已达，模拟器在回位中终止，未严格报完 |

## 提起不同形状的物品

| 原片 | 组别与布局 | 判定 | 观察重点 |
|---|---|---|---|
| [头部](media/green-bottle.mp4) | forms-pickup-dev · 1 | 通过 | 绿色水瓶抓起 10 厘米 |
| [头部](media/headphones.mp4) | forms-pickup-new · 0 | 通过 | 棕色耳机，首次成功 |
| [头部](media/whisk-head.mp4) | margins-pickup · 2 | 通过 | 细柄打蛋器，截面检查后抓起 |
| [右腕](media/whisk-wrist.mp4) | margins-pickup · 2 | 通过 | 右腕观察细长目标 |
| [头部](media/bell.mp4) | margins-pickup · 4 | 通过 | 黄铜色手铃，夹持上部 |
| [头部](media/saucepan.mp4) | margins-pickup · 6 | 未通过 | 首次测量，锅身未找到足够的手指净空 |
| [头部](media/power-bank.mp4) | margins-pickup · 7 | 通过 | 首次测量，黑色充电宝提起 |

## 三件堆叠与杂物干扰

| 原片 | 组别与布局 | 判定 | 观察重点 |
|---|---|---|---|
| [头部](media/wood-motion.mp4) | sense-stack · 3 | 通过 | 腕部运动检查后完成堆叠 |
| [头部](media/wood-cross.mp4) | sense-stack · 4 | 通过 | 换一个夹持方向完成 |
| [头部](media/wood-turn.mp4) | sense-stack · 5 | 通过 | 再次用垂直于原方向的抓法完成 |
| [头部](media/wood-stop.mp4) | sense-stack · 7 | 未通过 | 首次布局，爪内相对位置未确认 |
| [头部](media/clutter-plain.mp4) | sense-clutter · 0 | 通过 | 找到三个目标，完成堆叠 |
| [头部](media/clutter-contact.mp4) | sense-clutter · 2 | 通过 | 在干扰物中完成堆叠 |
| [头部](media/patterns-first.mp4) | sense-patterns · 3 | 通过 | 首次布局，完成堆叠 |
| [头部](media/patterns-boundaries.mp4) | margins-patterns · 0 | 通过 | 双边检查通过，完成堆叠 |
| [头部](media/patterns-resumed.mp4) | margins-patterns · 2 | 通过 | 续跑的首个未完成布局，有完整原生终局 |
| [头部](media/patterns-shift.mp4) | margins-patterns · 4 | 通过 | 已见偏移失败，调整抓放顺序后成功 |
| [头部](media/patterns-new.mp4) | margins-patterns · 5 | 通过 | 首次布局，完成堆叠 |
| [头部](media/brush-head.mp4) | margins-first · 2 | 未通过 | 误选梳子头，闭爪后停止 |
| [右腕](media/brush-wrist.mp4) | margins-first · 2 | 未通过 | 右腕可见误选的梳子头 |
| [头部](media/brush-fixed.mp4) | precontact-clutter · 2 | 通过 | 重选浅色方块，这次完成 |

## 材质核验后的同一控制器

| 原片 | 组别与布局 | 判定 | 观察重点 |
|---|---|---|---|
| [头部](media/material-before.mp4) | precontact-clutter · 4 | 未通过 | 未补齐桌面时，候选框回复无效 |
| [头部](media/material-after.mp4) | restored-clutter · 4 | 通过 | 补齐桌面后，同一布局成功 |
| [头部](media/brush-restored.mp4) | restored-clutter · 2 | 未通过 | 同一布局重新渲染，第二件双边检查未通过 |
| [头部](media/material-first.mp4) | restored-clutter · 8 | 未通过 | 首次布局，后续无法重新找到轮廓 |

## 腕部和杂物桌面的对照图

横移组第 6 号的左腕在第 150 步只有 12 个区域达到外观要求。该回合没有完成对递交要求的判读。更多测量见[光照与轮廓对照](exposure.csv)。

| 第 135 步，闭爪 | 第 149 步，保持 | 第 150 步，停止 |
|---|---|---|
| ![闭爪](views/flight-closed.png) | ![等待判读](views/flight-waiting.png) | ![画面变化时停止](views/flight-stop.png) |

首次布局中第 10 号的同一只腕部相机，从接近前的空爪到收到要求，再到松开并撤离。见[新布局腕部核对](wrist-fresh.csv)。

| 下探前 | 收到改口 | 物体已放开 |
|---|---|---|
| ![空爪](views/follow-10-approach.png) | ![悬停](views/follow-10-received.png) | ![已松开](views/follow-10-released.png) |

杂物中梳子的头部被当成了方块。这个布局后续曾改选正确物体，在补齐桌面材质后又在另一件上失败。见[接近时的测量](precontact.csv)和[材质对照](material-pairs.csv)。

| 初见桌面 | 接近目标 | 误夹梳子 |
|---|---|---|
| ![桌面全貌](views/brush-table.png) | ![腕部靠近](views/brush-approach.png) | ![闭爪](views/brush-closed.png) |

| 第 2 号布局，缺少模板 | 同一布局，同一观察步，补齐后 |
|---|---|
| ![原始条件](views/material-02-before.png) | ![补齐材质的条件](views/material-02-restored.png) |
