# Camera / Core 交接说明：职责边界、打包和验收

日期：2026-11-02。接手方：Camera 负责人、配套 Core / 前端负责人。

适用 Camera 分支：`feat/guiguo1031/camera-config-decoupling`。
本文以该分支当前源码为准；交付时记录实际 HEAD 和 `build_manifest.json`。
历史 tag `v1.0.2-test1031` 与当前 HEAD 已不一致，不能用旧 tag 代替最新源码。
本文不表示既有设备或旧交付目录中的 Deb 已升级。

## 1. 接手前先确认的五件事

1. **Camera 默认在宿主机运行。** `apex-camera.service` 使用宿主 ROS/CUDA；
   `apex-camera-docker.service` 才是可选的 Camera Runtime 容器执行器。
2. **Camera Deb 提供程序和相机配置。** 加载镜像不会安装新版程序，也不会自动切换执行器。
3. **Core 提供公共管理和业务协作。** Camera 型号、接线、分辨率、帧率等由 Camera Provider 管理。
4. **已编译工作区在 Thor、Orin 上用同一条命令打包。** 各平台分别使用自己编译的产物。
5. **录制路径/权限职责的新调整已撤销。** 当前保留原存储准备流程及其已知联系，见第 4 节。

## 2. Camera 与 Core 的职责边界

| 事项 | Camera 负责 | Core / 公共层负责 |
| --- | --- | --- |
| 相机程序 | 采集、编码、拼图、视频发布、Camera 录像、信令服务 | 消费约定的话题/接口，不打包相机实现 |
| 型号与接线 | profile、CSI/USB 来源、左右槽位、尺寸、帧率、安装翻转及参数校验 | 不在 Core schema 中重新增加相机型号或腕部相机字段 |
| 相机配置 | 自己的候选/已应用 revision、历史、校验、Apply 和回滚 | 通用 API 转发、认证与模块发现 |
| 启停与健康 | 包内 unit、启动器、执行器、健康检查和相机恢复 | 通用模块生命周期、前端启停入口、日志展示 |
| ROS 通信 | 在实际执行环境安装和加载所选 RMW 插件 | 发布公共 Domain、DDS、网卡、namespace 等上下文 |
| 联合录像 | 接收开始/停止及本次 `save_dir`，返回真实结果 | 协调机器人数据录像、会话目录与 Camera 请求 |
| 存储权限 | Camera 账户、附加组、自己的默认目录；保留现有安装钩子 | 现有共享录像根目录、GID、setgid 和 ACL 准备逻辑 |
| 安装迁移 | 识别并备份已知旧 Camera 服务、DropIn 和模块注册 | Core 只清理其已知历史 Camera 资产，不重建旧相机服务 |
| 平台依赖 | 声明用户态运行依赖，维护平台适配 | BSP/设备树/内核模块/NVIDIA 驱动由宿主平台交付负责 |

Camera 不负责创建有效硬件绑定、替换 BSP 或签发遥操授权。
当前 ZED 采集使用既有 GMSL/Argus 驱动链，不依赖 ZED SDK。

### 2.1 文件和配置归属

| 路径 | 归属与用途 |
| --- | --- |
| `~/.tj_config/apex-camera/` | 部署用户目录下的 Camera 配置仓库，由 Camera Provider 维护 |
| `~/.tj_config/apex-core/` | Core 配置；历史 `apex-beta` 兼容迁移由 Core 处理 |
| `~/.tj_config/apex-tool/` | Tool 自己的配置，Camera 不读写 |
| `/opt/kernelmind/apex_camera/` | Camera Deb 的程序、配置管理器、Python vendor、私有录像库和执行器 |
| `/etc/apex-camera/runtime.env` | Camera 自己的运行桥接信息，包含配置根目录等 |
| `/etc/apex/modules.d/camera.yaml` | Camera 包的模块注册和当前执行器选择；位于 apex 目录不代表由 Core 接管实现 |
| `/usr/share/apex/module-config/camera/manifest.json` | Camera Provider 注册，协议版本 1 |
| `/etc/apex/module-runtime.env` | Core 发布的公共 ROS 上下文，不是相机业务参数文件 |
| `/var/lib/apex-camera/` | Camera 状态、锁、就绪标记和默认录像目录 |
| `/var/log/apex-camera/`、`/var/cache/apex-camera/` | Camera 日志及缓存 |

配置目录位于部署用户的 home，但 Camera 服务身份是独立的 `apex-camera` 系统账户，
UID/GID 由系统分配，不能写死成 978 或部署用户的 1000。
配置迁移和必要的 home 遍历 ACL 由安装器负责；不要手工修改生成的 revision 文件。

### 2.2 配置接口与前端约定

前端通过 Core 网关访问 Camera Provider，Core 不解释或持久化 Camera 参数。

| HTTP 接口 | 用途 |
| --- | --- |
| `GET /api/v1/module-configs` | 发现独立配置模块 |
| `GET /api/v1/modules/camera/config` | 当前候选/应用状态 |
| `GET /api/v1/modules/camera/config/schema` | Camera schema |
| `PATCH /api/v1/modules/camera/config` | 保存候选配置，携带 `base_revision`、`schema_version`、`patch` |
| `POST /api/v1/modules/camera/config/validate` | 校验 |
| `GET /api/v1/modules/camera/config/apply-readiness` | 检查应用条件 |
| `POST /api/v1/modules/camera/config/apply` | 按 revision 应用 |
| `GET /api/v1/modules/camera/config/history` | 历史 |
| `POST /api/v1/modules/camera/config/rollback` | 回滚请求，后续按 Provider 返回的候选/已应用状态处理 |
| `GET /api/v1/modules/camera/config/runtime` | 实际配置/运行信息 |

保存与应用分开；录制期间不允许应用会重启 Camera 的配置。写操作遵循 Core 现有
`X-Apex-Config-Token` 规则，不在文档或日志里公开令牌。
前端维护独立 Camera 配置页并展示真实错误；驱动选择、端口默认值和校验规则由 Camera 提供。

配套 Core 需具备通用 Provider 协议 1、模块生命周期和公共 ROS 上下文导出能力。
宿主控制服务还需能切换到 Camera 数据账户；当前实现已包含相关 `CAP_SETUID` 修复。
验收应检查这些能力，不能仅凭 Core 的版本字符串判断兼容。

### 2.3 公共 ROS/DDS 上下文

当前仅传递以下六个变量：

```text
ROS_DOMAIN_ID
ROS_LOCALHOST_ONLY
APEX_ROS_NAMESPACE
RMW_IMPLEMENTATION
CYCLONEDDS_URI
APEX_CYCLONEDDS_INTERFACE
```

Camera 将所需公共数据快照到 `/run/apex-camera-context/`，不挂载 Core 私有配置目录。
当前文件型 CycloneDDS 配置约定为 `/etc/apex/cyclonedds.xml`。
Core 容器与宿主 Camera 使用各自 ROS 库；选择 CycloneDDS 时，两侧执行环境都要有对应插件。
Camera Deb 已声明 `ros-jazzy-rmw-cyclonedds-cpp` / `ros-humble-rmw-cyclonedds-cpp`。

## 3. 平台、Runtime 与相机映射

### 3.1 当前交付矩阵

| 项目 | Thor / N1100 | Orin |
| --- | --- | --- |
| 宿主目标 | Ubuntu 24.04、L4T 38.4 | Ubuntu 22.04、L4T 36 |
| Camera ROS / CUDA | Jazzy / CUDA 13 | Humble / CUDA 12 |
| GPU 构建目标 | SM110 | SM87 |
| Deb 文件标识 | `1.0.2t_jazzy_arm64` | `1.0.2o_humble_arm64` |
| Debian 包名 | `kernelmind-apex-camera-n1100` | `kernelmind-apex-camera-orin` |
| 可选 Camera Runtime | `teleoperation-apex-camera:1.0.0-thor-cuda13` | `teleoperation-apex-camera:1.0.0-orin-cuda12` |

Deb 内部 `Version` 都是 `1.0.2`；`t/o` 和 `test1102` 用于区分文件名。
源码 ROS package 的版本号是独立版本域，不用于推断 Deb 或 Runtime 版本。
Core Common Runtime `teleoperation-apex-runtime:1.0.4` 与上表的 Camera Runtime 是不同镜像。

**默认原生执行：** 程序来自 Deb，ROS/CUDA/GStreamer/驱动用户态库来自宿主。
此时无需为运行 Camera 加载 Camera Runtime 镜像。

**可选 Docker 执行：** 容器使用匹配的 Camera Runtime 提供环境，
只读挂载 Deb 提供的 `/opt/kernelmind/apex_camera/` 并覆盖旧镜像应用入口。
加载镜像不会改变当前执行器。旧 `1.0.0` 镜像可按平台环境校验复用，实际采集/录像仍须验收。

### 3.2 型号与标准接线

安装菜单的头部型号：`s56`、`sh5`、`zedx_mini`。
腕部型号：`sh5`、`sh3`、`d405`、`zedx_one_s_fisheye`。

| CSI 槽位 | Thor | Orin |
| --- | --- | --- |
| ZED 头左 / 头右 | `csi://1` / `csi://0` | `csi://1` / `csi://0` |
| S56、SH5 头左 / 头右 | `csi://0` / `csi://1` | `csi://0` / `csi://1` |
| CSI 腕左 / 腕右 | `csi://2` / `csi://3` | `csi://4` / `csi://5` |

`0123/0145` 是端口集合，不能用来替代 ZED 的左右顺序。
已有配置在菜单直接回车时保留；明确重选型号会规范已知标准接线，自定义 CSI 接线保留。
SH3 要提供实际 V4L2 路径；D405 默认使用 `/dev/rgbd_cam/{left,right}/{color,depth}`，
稳定绑定由现场平台准备。详见 [安装型号说明](INSTALL_CAMERA_MODELS.md)。

## 4. 录像协作的现状：保留原流程

联合录像使用 `marvin_msgs/srv/VideoCapture`，默认服务 `/recorder/set_recording`：

```text
请求：start_stop（bool）、save_dir（string）
响应：success（bool）、message（string）
```

Core 录像协调器组织会话，并把 `<bag>/video` 传给 Camera。Camera 接收显式 `save_dir`；
为空时使用自己的 `recorder.directory`。Camera 写入失败应返回真实错误。
当前 Gento 默认 `camera_required: false`，Camera 录像失败可保留机器人数据录像并记录错误；
设为 true 时，Camera 失败会使联合录像启动失败。验收时必须分别看数据和视频结果。

**以下是当前保留的联系，不得描述成已完成解耦：**

- Camera 安装器仍探测 Core 内部
  `/opt/kernelmind/apex/current/install/apex_backend/share/apex_backend/scripts/prepare_recording_storage.sh`。
  检测到对应条件后调用公共命令 `apexctl prepare-recording-storage`。
- 此可选安装步骤返回 75 时警告继续；其他错误仍中止 Camera 包配置。
- Core 保留原有 `apex-recording-storage.service`，它是一次性权限初始化服务，执行后退出。
- 本轮存储职责拆分、`apex-recording-storage-strict.service` 和新增严格录像前检查已撤销。
  当前不应宣称所有录像入口都具备新的缺盘/挂载严格检查。

接手后保持现有录制路径和权限流程。若未来继续拆分，需要 Camera、Core 双方另行确认
公共接口、安装时序和录像前检查，不能只删除探测代码。

## 5. 日常打包：复用已经编译的工作区

### 5.1 前提

- 在目标平台本机编译：Thor 使用 Jazzy/CUDA 13，Orin 使用 Humble/CUDA 12。
- 工作区布局如下，使用隔离 install 布局；两台机器分别编译自己的 `build/install`。
- `src/gmsl_quadcam` 包含最新分支及 `.git`，Camera 源码已提交且工作区干净。
- 源码和 `install` 应对应同一次编译。脚本不会替换已经编译好的消息实现。
- 普通用户执行打包，不用 `sudo bash`。宿主原生编译依赖和 `python3-yaml` 已安装。

```text
~/gmsl_ws_guiguo/
├── src/
│   ├── gmsl_quadcam/
│   └── marvin_msgs/
├── build/
├── install/
│   ├── gmsl_quadcam/
│   └── marvin_msgs/
└── log/
```

### 5.2 Thor 与 Orin 使用同一条命令

```bash
cd ~/gmsl_ws_guiguo
bash src/gmsl_quadcam/packaging/package_camera_workspace.sh --version 1.0.2 --test-suffix test1102
```

脚本根据宿主 L4T 自动选择平台。没有自动识别时可显式传 `--platform thor` 或
`--platform orin`；该参数只选择已有产物的打包规则，不做交叉编译。
工作区路径不同，用实际目录替换 `cd`；也可指定 `--workspace /实际工作区`。

两平台的产物分别为：

```text
Thor：~/apex_camera_package_1.0.2t_test1102_<时间>/
      Apex-cam_v1.0.2t_jazzy_arm64_test1102.deb

Orin：~/apex_camera_package_1.0.2o_test1102_<时间>/
      Apex-cam_v1.0.2o_humble_arm64_test1102.deb
```

输出目录同时包含 `build.log`、`SHA256SUMS`、`build_manifest.json`。
可用 `--output /绝对输出目录` 固定位置；同名 Deb 已存在时选择其他目录。
省略 `--test-suffix` 就不带测试后缀。

该入口不要求设置 `CAMERA_IMAGE`、`CAMERA_APEX_DEPLOY_DIR` 或提前加载 Docker 镜像。
它自动记录对应平台 Camera Runtime 1.0.0 的引用，并清理相关旧构建环境变量。

### 5.3 消息版本和私有录像库

- **本工作区打包入口已取消 `marvin_msgs` 历史固定版本比较。**
  快照实际消息源码，记录 `marvin_msgs_source_commit/tree`；快照 commit 不是原 Core 仓库提交。
  这里保留来源记录，后续仍需按录像 RPC 做兼容验收。
- 原有正式完整构建入口仍保留固定输入/版本校验；不要把两套入口混用。
  老的 `build_camera_application.sh` 还需要配套 Core Git 输入和已加载的环境镜像。
- 不重新编译 Camera；Thor 缺少私有 Jazzy writer 时会单独编译该依赖。
  当前 helper 支持宿主 `ros-jazzy-rosbag2-cpp 0.26.11-*`，有效缓存会复用。
  它修复文件消息计数，随 Deb 放在 `/opt/kernelmind/apex_camera/lib/`，不替换宿主 `/opt/ros`。
  Orin/Humble 不使用这份补丁。
- `build_manifest.json` 标明 `application_recompiled: false`、`hardware_acceptance: false`。
  完成打包后，还需进行第 7 节的实机验收。

## 6. 安装、升级和运行

### 6.1 默认原生方式

在产物目录执行。升级前先正常结束录像，再停止已经安装的 Camera 执行器：

```bash
sha256sum -c SHA256SUMS
for unit in apex-camera.service apex-camera-docker.service apex-camera-health.service; do
  if systemctl cat "$unit" >/dev/null 2>&1; then
    sudo systemctl stop "$unit"
  fi
done
```

安装对应平台的一个包：

```bash
# Thor
sudo apt install --reinstall ./Apex-cam_v1.0.2t_jazzy_arm64_test1102.deb
```

```bash
# Orin
sudo apt install --reinstall ./Apex-cam_v1.0.2o_humble_arm64_test1102.deb
```

同版本测试包使用 `--reinstall`，避免内部 Version 都为 1.0.2 时跳过更新。
安装菜单选择头部和腕部型号；安装不自动采图，也不自动启动 Robot/Tool/Teleop。
升级会保留现场配置和可能保留的执行器选择，以 `/etc/apex/modules.d/camera.yaml` 为准。
首次安装默认选原生，安装后通过前端独立 Camera 配置页核对候选与已应用状态。

有配套 Core 时：

```bash
sudo apexctl start camera
sudo apexctl status camera
sudo apexctl health camera
sudo journalctl -u apex-camera.service -b -n 80 --no-pager
```

单独运行 Camera、未安装 Core 时，原生启停使用
`sudo systemctl start apex-camera.service` / `sudo systemctl stop apex-camera.service`。
这不提供 Core 的前端网关或联合录像协调能力。

### 6.2 可选 Docker 方式

只有明确选择容器执行时才需要 Camera Runtime 镜像。先结束录像并停止两个执行器，
再加载对应平台镜像；以下以 Thor 为例：

```bash
sudo docker load -i ./teleoperation-apex-camera_1.0.0_thor_cuda13_jazzy_arm64.tar
sudo /opt/kernelmind/apex_camera/bin/camera-select-executor docker
sudo apexctl start camera
sudo systemctl status apex-camera-docker.service --no-pager -l
```

Orin 使用对应的 `teleoperation-apex-camera_1.0.0_orin_cuda12_humble_arm64.tar`。
执行前确认导入标签与第 3 节一致；当前镜像选择和录像挂载祖先在 Camera 自己的
`/etc/apex/camera-runtime.json` 中维护。
切换后按配套 Core 支持的方式刷新 Backend 模块发现，再刷新前端页面；
若 Backend 缓存了旧注册，按维护流程重新加载或重启 Backend。
两个执行器不能同时占用相机。

切回原生时，同样先停止两个执行器，再执行：

```bash
sudo /opt/kernelmind/apex_camera/bin/camera-select-executor host
sudo apexctl start camera
```

## 7. 实机验收与常见问题

交付负责人至少记录平台、Camera/Core/UI 实际版本、源码 SHA、Deb SHA256、当前执行器，
并完成下面的功能验收。本交接文档不新增实机验收结论。

- 包配置完成：`sudo dpkg --audit` 无当前交付的半配置错误。
- 原生 `FragmentPath` 来自 `/lib/systemd/system/` 或 `/usr/lib/systemd/system/`，
  User 为 `apex-camera`，ExecStart 使用包内 `camera-launch`；Docker 则检查对应 Docker unit。
- 前端独立页面能读取、保存和应用；重启后保留，录制中 Apply 正确阻止。
- 逐个遮挡镜头确认四槽位，尤其是 ZED 头部 1/0；核对翻转、尺寸和帧率。
- 实际预览、断连/重连、停止/重启；Thor 启动会重置 Argus，验收时独占 Argus。
- 外接录像盘按现场要求确认真实挂载和权限，再做一次开始/停止录像及回放。
  联合录像分别检查机器人数据和视频文件、元数据，核对 Camera 录制错误信息。

| 现象 | 优先检查 |
| --- | --- |
| 加载不到 `librmw_cyclonedds_cpp.so` | 原生查宿主对应 ROS 插件及库路径；Docker 查容器环境。加载镜像不补宿主库 |
| CycloneDDS 网卡无名称/地址 | 公共上下文、`APEX_CYCLONEDDS_INTERFACE`、实际网卡及 DDS XML |
| 前端配置页 Operation not permitted | Core host-control 版本与身份切换权限；Provider 注册是否 root 所有且不可被组/其他用户写 |
| 服务 skipped 或旧启动路径不存在 | 主 unit 和 DropIn。已知旧模板自动备份迁移；未知现场定制需人工核对 |
| 模块显示 not_installed | `/etc/apex/modules.d/camera.yaml` 是否仍是旧 required_paths 注册 |
| 安装提示缺盘、返回 75 | 当前可选初始化只对 75 警告继续；实际录像前补齐磁盘和权限，其他错误仍需处理 |
| 打包仍报消息固定 tree 不一致 | 是否确实同步了最新工作区入口及 `.git`，是否误用了旧正式构建入口 |
| 打包报 Camera 源码 dirty | 提交所需源码后再打包；不要将尚未提交的脚本误当作已发布版本 |
| `Unsupported rosbag2 version` | 当前 Thor writer helper 支持范围与宿主包版本；由 Camera 同事处理依赖适配 |

安装兼容细节见 [1025 交付核对](INSTALL_COMPATIBILITY_20261102.md)。
旧 1.0.1 Deb 不会因为本源码修复自动更新，需要重新打包安装。

## 8. 接手修改时保持的约定与源码导航

增加相机型号时由 Camera 修改 profile、schema/型号选择、默认接线和必要平台代码，
并验证安装菜单及前端展示；Core 不增加型号特判。变更公共接口、录像消息或保存目录约定时，
先与 Core/前端负责人约定兼容行为，并做联调。当前录制路径流程按第 4 节保持原状。

| Camera 源码 | 用途 |
| --- | --- |
| [package_camera_workspace.sh](../packaging/package_camera_workspace.sh) | 日常已有工作区打包 |
| [configure_camera.py](../module_config/configure_camera.py) | 安装型号菜单和标准端口 |
| [provider.py](../module_config/provider.py) | 配置协议、revision 与 Apply |
| [runtime_context.py](../module_config/runtime_context.py) | Camera 配置路径和公共 ROS 上下文 |
| [camera-account-setup](../packaging/control_plane/common/camera-account-setup) | 账户与现有录像权限安装钩子 |
| [camera-migrate-legacy-unit](../packaging/control_plane/common/camera-migrate-legacy-unit) | 已知旧服务/注册/DropIn 迁移 |
| [stage_camera_control_plane.sh](../packaging/control_plane/stage_camera_control_plane.sh) | 服务、Provider 注册和平台工厂接线 |
| [prepare_camera_private_writer.sh](../packaging/formal/internal/prepare_camera_private_writer.sh) | Thor 私有录像依赖 |

Core 对应导航：`Apex_Deploy/UI_node/apex_backend/apex_backend/module_config_routes.py`、
`module_config_provider.py`、`module_lifecycle.py`、`config_renderer.py`；
存储准备在 `UI_node/apex_backend/scripts/prepare_recording_storage.sh`，
联合录像协调在 `robot_node/gento_replay/src/gento_replay_node.cpp`。

Camera 本身没有 Core Deb 的硬依赖；现有公开管理、通信和录像协作仍需双方保持兼容。
目前未落地的存储职责新拆分不要写入发布说明或现场安装步骤。
