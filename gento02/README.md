# Gento02 机器人接入

本目录保存 Gento Luna v3 680 的官方资源、控制适配和实机验收记录。双臂关节控制、模型工具帧位姿增量、有限夹爪动作、四路 GMSL 图像及两台 RealSense RGB-D 已接入 RPent/JSONL，支持到位检查、取消和断连停止。现有 agent 继续使用 workspace 下的 [src/gpt_g1](../src/gpt_g1/)；本目录没有 G1 代码或资源副本。

2026-11-12 从 `user@10.252.54.98` 导入，机器人当前 release 为 `1.1.7.4`，当前生效配置型号为 `Gento_luna_v3_680`。文件来源、大小及 SHA-256 记录在 `manifests/`。

```text
gento02/
├── sdk/                          Gento SDK 4.7.1、源码、示例、文档及多平台动态库
│   └── sensing-sgMIX-2.0.0/      厂家 EEPROM 字段定义和 SDK 参考，固定提交版本
├── assets/marvin_description/    当前型号 URDF、网格、MuJoCo 模型和显示入口
├── config/
│   ├── robot.json               接入索引：地址、SDK、模型、ROS、相机和夹爪
│   ├── joint_mapping.json       双臂、机身、头部的关节顺序、限位及末端坐标
│   ├── calibration/             官方相机参数索引及本机 RealSense 设备标定导出
│   ├── robot_snapshot/          生效配置、待应用配置、HTTP 接口与状态快照
│   └── ssh_known_hosts          用户核实后的机器人 SSH 公钥
├── reference/
│   ├── robot_install/           机器人侧消息定义、控制/IK/夹爪/相机配置和 API 资料
│   └── robot_runtime/           机器人侧 SDK、版本清单及 DM 夹爪运行文件
├── gento_agent/                 Gento 后端、通信、关节技能与机器人侧执行器
├── native/                      使用机器人已安装 ROS 接口的 C++ 发布器
├── rpent_robot/                 RPent 机器人入口（原 RPent 目录通过链接加载）
├── docs/                        控制用法、接入说明、官方相机参数的适用范围
├── observations/                四路相机实读样张、视频片段和运行证据
├── scripts/                     连接、启动、采集、官方标定导出和校验
└── manifests/                   导入清单、来源与校验结果
```

主要入口：

- [天机项目资料索引（2026-10-29）](reference/tianji-2026-10-29/README.md)：按用途查找本地资料包中的规格书、操作手册、模型和诊断记录。
- [控制链路启动与使用](docs/CONTROL.md)、[基础关节验收](observations/control_20261112/acceptance.json)、[相机/夹爪/RGB-D 验收](observations/extension_20261112/acceptance.json)

- [位姿增量与真实 Agent 夹爪验收](observations/basic_control_20261112/acceptance.json)
- [机器人接入配置](config/robot.json)
- [URDF](assets/marvin_description/urdf/Gento_Luna_v3_680/Gento_Luna_v3_680.urdf)：52 个 link，22 个旋转关节，29 个固定关节。
- [网格目录](assets/marvin_description/meshes/Gento_Luna_v3_680/)：50 个文件，约 99 MiB；URDF 引用的 47 个网格全部存在。
- [MuJoCo 模型与场景](assets/marvin_description/mjcf/Gento_Luna_v3_680/)：4 份 XML，网格及 include 引用完整。
- [SDK 使用说明](sdk/Gento-SDK-4.7.1/README.md)、[SDK API](sdk/Gento-SDK-4.7.1/C_HTML/index.html)
- [机器人 HTTP/WebSocket API](reference/robot_install/apex_backend/share/apex_backend/docs/API.md)、[实际 OpenAPI 快照](config/robot_snapshot/api/openapi.json)
- [接入说明](docs/INTEGRATION.md)、[本地校验结果](manifests/verification.json)
- [几何、逆解、夹爪与抓放状态](docs/MANIPULATION.md)、[实机只读几何验收](observations/manipulation_20261112/live_tools/report.json)
- [官方相机参数索引](config/calibration/index.json)、[设备 EEPROM 标定](config/calibration/gmsl_factory/calibration.json)、[参数适用说明](docs/CAMERA_CALIBRATION.md)
- [四路去畸变样张](observations/gmsl_calibration_check_20261112/four_views_undistorted.jpg)、[双目校正样张](observations/gmsl_calibration_check_20261112/stereo_rectified_preview.jpg)

离线检查：

```bash
cd /home/lzf/workspace/gento02
python3 scripts/verify_bundle.py
```

该命令检查导入文件和 SDK 哈希、URDF 连通性、URDF/MJCF 资源引用及 SDK 本地加载，不连接控制器。SDK Python 封装另已在现有 agent 的 Python 3.10.22 环境中完成导入及版本读取，返回 `00040701`，未建立机器人连接。

机器人侧 URDF、SDK 和接入资料已保存，运动路径使用现有官方 ROS user 输入复用器。左右腕各完成一次 0.01 rad 小幅往返，主动取消、客户端心跳中断停止及 RPent 原位保持也已通过。相机宿主服务实际运行，四路 1280×720 图像均已读取并解码；旧 API 的 `failed/stopped` 来自选中了失败的 Docker 服务，不代表宿主相机停止。

已从机器人四路 GMSL 的只读 EEPROM 取得 S56 左右内参、约 59.879 mm 的双目基线和 R/T，以及两只 SHW5G 各自的内参。按厂家 sgMIX 字段定义解析，所有已存在数据块的 CRC 校验通过；图像核对确认当前头部话题与 EEPROM 左右目标号相反，索引已记录正确映射。之前仅查到 profile 未提供内参，不能据此判断设备 EEPROM 没有标定。

本机 D435、D455 的设备标定已保留并与官方工具核对，两台设备均已通过安装的官方 librealsense SDK 实读 RGB-D，并使用 `rs2::align` 将深度配准到各自彩色图。agent 按设备序列号读取，未指定头部/腕部安装位置。仍缺相机到机器人安装坐标系的外参，不能用双目内部 R/T 或 URDF 的零偏置 `eyes_link` 代替。已读取 22 个关节及双侧夹爪反馈。用户确认电源正常后，使用官方接口清除了锁存故障；验收结束时状态为 `[2,2,1,2,0,0]`，控制源 `idle=0`，无活动任务。双侧夹爪已用官方话题完成 0 → 0.08 → 0 rad 电机目标测试，确认小幅收拢；返回零目标的实测偏差约 0.03–0.04 rad，不能声称精确恢复原始开度。正常使能状态为 1，状态 0 是未使能，启动脚本不自动复位或使能。尚未验证接触/夹持、视觉抓放或完整自主物体任务。

使用现有 RPent planner 配置启动观察任务：

```bash
cd /home/lzf/workspace/gento02
bash scripts/connect.sh tunnel
bash scripts/connect.sh status
bash scripts/connect.sh vision-start
bash scripts/rpent.sh --gento-backend gento-readonly \
  --gento-instruction '读取机器人状态和 head_left 图像，报告实际看到的内容，以 agent_observation 结束。'
```

首次部署或机器人重启后需启动项目桥接进程，步骤见 [CONTROL.md](docs/CONTROL.md)。`gento-control` 开放有限关节、模型工具位姿增量和夹爪动作；基础控制不以相机安装外参或指尖 TCP 标定为前提。夹爪默认返回稳定反馈，严格到位检查可用 `completion="target"`；启动本身不清错、不使能、不回零。运行数据在 `runs/`，本地令牌和 SSH socket 在 `.runtime/`，二者不进入资料清单。
