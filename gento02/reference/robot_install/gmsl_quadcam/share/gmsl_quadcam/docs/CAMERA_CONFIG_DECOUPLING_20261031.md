> 2026-11-05 更新：本文的独立默认录像路径和 recording_parent 描述已被
> [Core 统一录制路径接口](api_updates/API_UPDATE_20261105_camera_recording_storage_context.md) 替代。

# Camera 1.0.2 test1031：应用归 Deb，环境归 Runtime

这是 1031 整合过程记录。当前运行方式、打包入口和已撤销的录像职责调整，以
[2026-11-02 Camera / Core 交接说明](CAMERA_CORE_HANDOFF_20261102.md)为准。

分支：`feat/guiguo1031/camera-config-decoupling`。源码目录：`~/gmsl_quadcam`。
本轮功能整合、交付边界调整和修复合并为一个提交，历史 tag 为 `v1.0.2-test1031`。
后续补修已合入分支 HEAD，与历史 tag 不再相同；未推送时需要连同 `.git` 同步。

## 最终交付边界

```text
Camera Deb：相机程序 + marvin_msgs + Python vendor + 启动脚本 + 配置管理 + 私有录制库
Camera Runtime：ROS + CUDA + GStreamer + 平台系统依赖
Docker：只读挂载 /opt/kernelmind/apex_camera，运行 Deb 提供的程序
```

容器显式覆盖镜像 ENTRYPOINT，整份 Deb 应用目录只读挂载。启动、健康检查和录制统一
使用 Deb 中的代码与 Python vendor；jsonschema、attrs、pyrsistent 随 Deb 私有打包，
无需为了这些配置依赖升级旧环境。Jazzy 私有 rosbag2 writer 同时供 host/Docker 使用。
应用环境脚本清理旧镜像残留的 ROS/Python 应用路径，只加载系统 ROS 和挂载的 Deb overlay。
宿主 `/opt/ros`、`/usr/lib` 不挂入运行容器。

旧 `1.0.0` 镜像即使含有旧相机程序，也可以作为候选环境；容器使用挂载的 Deb 程序，
不会因镜像缺少 `camera-config-api=1` 而拒绝。仍检查 arm64、平台、ROS、CUDA 和 L4T。
能否实际采集/录制由最终实机验证确认，不能单凭标签保证兼容。缺少 Python/系统依赖时
需要补一版环境，不能靠挂载宿主系统库解决。

新建环境镜像会移除旧应用目录，不再 COPY 相机 install、module_config、启动脚本或
应用私有 writer。环境版本与 Deb 版本独立，例如 `1.0.2t` Deb 可配兼容的 Thor `1.0.0`
环境；环境变化时再独立升级。历史应用镜像缓存/镜像内 metadata 补丁路径已退役。

| 平台 | Deb 文件示例 | 默认环境镜像 |
| --- | --- | --- |
| Orin | `Apex-cam_v1.0.2o_humble_arm64_test1031.deb` | `teleoperation-apex-camera:1.0.0-orin-cuda12` |
| Thor/N1100 | `Apex-cam_v1.0.2t_jazzy_arm64_test1031.deb` | `teleoperation-apex-camera:1.0.0-thor-cuda13` |

Deb 内部版本保持 `1.0.2`，`test1031` 是独立的文件名测试编号。每个 Deb 包含
`application-manifest.json`，记录实际源码 SHA、平台和构建环境 image ID。

## 配置和其他项目

ZED 头部在 Thor 和 Orin 上均为左 1、右 0；其他头部型号保持左 0、右 1。CSI 腕部在 Thor 上为左 2、右 3，Orin 上为左 4、右 5。因此 ZED 组合按头左/头右/腕左/腕右排序为 Thor `1/0/2/3`、Orin `1/0/4/5`。平台和型号对应的工厂配置在打包阶段生成，已有客户配置不由工厂文件覆盖。

安装时的头部/腕部型号菜单、USB 设备路径及无人值守预设见 [Camera 型号选择](INSTALL_CAMERA_MODELS.md)。

保留 1017 基线 `69bb1cd` 的账号、模块管理、原生/Docker 执行器及正式入口；合入
`feat/lingjing-zedx-mini-one-s@af19ea0` 的灵境 profiles、Thor 分组 CSI、D405 稳定路径、
主帧配对和采集时间戳贯穿编码/MCAP。原生运行仍是包安装后的默认选项，不自动启动。
本次实机验证使用下述显式 Docker 选择流程。

配置独立存储于部署用户的 `~/.tj_config/apex-camera/`，包含候选/已应用 revision 和历史。
升级将旧 `/var/lib/apex-camera/config/` 完整迁入新目录，并保留旧路径为兼容链接。
Camera 账号通过限定的目录遍历 ACL 访问部署用户家目录；配置仍由 Camera Provider 管理。
保存不自动应用，应用只作用于所选 Camera 执行器。锁和首帧标记分别在
`/var/lib/apex-camera/locks/`、`/var/lib/apex-camera/runtime/`，原生/容器共享。
首次安装迁移原生试制包或旧 Core 的已应用配置；升级保留独立配置，不激活未应用候选。
安装会将已识别的旧 Core 服务、旧模块注册及工作区/独立启动覆盖备份到
`/var/lib/apex-camera/legacy-units/`，恢复 Deb 启动入口；其他管理员自定义覆盖保持不动。
历史模板及可选缺盘返回 75 的处理见 [1025 交付兼容性核对](INSTALL_COMPATIBILITY_20261102.md)。

Core 和前端继续通过 `/api/v1/modules/camera/config`、schema、validate、apply-readiness、
apply、history、rollback、runtime 及 lifecycle 管理 Camera。本次交付方式调整不改变接口，
不增加前端驱动映射，也不重新引入 Core/Tool 相机参数。

只共享 `/etc/apex/module-runtime.env` 的公共 ROS/DDS 字段，启动前快照到
`/run/apex-camera-context/`；不挂载 Core 私有配置。录像 RPC 的显式 save_dir 仍须位于
Camera 的 recording_parent 挂载范围。默认相机录像目录为 `/var/lib/apex-camera/recordings`。

## 简化验证范围

按用户要求，正常打包只做：源码/冻结 marvin_msgs 身份、本机编译、Deb 身份和基础依赖检查。
Release 构建不编译测试目标。启动前只检查环境平台、已应用配置和挂载程序身份，不重复
扫描所有 ELF，也不先跑一次采集。预览、停止/重启、配置应用和录制收尾由实机最终验证。

`application-smoke` 和 `verify_camera_deb_environment.py` 保留为故障排查工具，不在每次
打包或启动时自动重复执行。构建 manifest 明确记录 `hardware_acceptance: false`。

## Thor 本机打 Deb

前提：ARM64 Thor/L4T38.4、宿主 Jazzy、CUDA13、colcon/CMake/C++ 和原有相机开发库，
以及 `/usr/src/jetson_multimedia_api` 头文件。Apex_Deploy Git 历史须能解析冻结的
marvin_msgs pin `b13cab0718fa2acfde9cd8dcaf87d33ee843fa42`；本机 Deb 构建不需要
Apex_backend 仓库或 Gento SDK 下载。

编译直接在 user 本机完成，不创建编译镜像，不通过 Docker 下载 CUDA 开发包。
源码由 Git archive 固定到独立 build.* 子目录，清除继承的 Core/旧构建 overlay。
jsonschema 4.17.3、attrs 23.2.0、pyrsistent 0.20.0 的通用纯 Python wheel 已随仓库固定，
打包时核验 SHA256 并放入 Deb 的 python/vendor；打包和安装时不需要 pip 联网。
容器仍只读挂载 Deb 程序；宿主与容器动态库兼容性由最终预览/录制实测确认。

```bash
(
  set -euo pipefail
  cd "$HOME/gmsl_quadcam"
  export CAMERA_APEX_DEPLOY_DIR="$HOME/gento_apex_package/src/Apex_Deploy"
  export CAMERA_IMAGE=teleoperation-apex-camera:1.0.0-thor-cuda13
  export CAMERA_TEST_SUFFIX=test1031
  export CAMERA_LOCAL_OUTPUT_DIR="$HOME/apex_camera_package_1.0.2_test1031_deb"
  sudo -v
  bash packaging/n1100/build_camera_n1100_local.sh --version 1.0.2 \
    2>&1 | tee "$HOME/camera-1.0.2-test1031-deb-build.log"
)
```

输出为该目录内的 Deb、`SHA256SUMS` 和 `build_manifest.json`，不再生成相机应用镜像 tar。
旧 `CAMERA_VENDOR_IMAGE` 环境变量暂可作为
本机入口的环境选择别名，新命令统一使用 `CAMERA_IMAGE`。

Orin 本机使用同一入口：

```bash
export CAMERA_IMAGE=teleoperation-apex-camera:1.0.0-orin-cuda12
export CAMERA_TEST_SUFFIX=test1031
bash packaging/build_camera_application.sh orin --version 1.0.2
```

原四个正式入口继续存在，源码远端冻结检查保留；N1100 正式入口仍由原发布机通过 SSH
编排。Deb 模式在构建机本机编译，Runtime 模式只生成环境。分别指定应用版本和环境版本，
不再为升级 Deb 同步执行 Runtime 构建。

## 安装和升级

在运行机器加载所选环境 tar 一次即可；同一台构建机已加载时省略。升级前结束录制并停止
Camera 两个执行器（首次安装时不存在的 unit 可跳过）。preinst 拒绝替换运行中 Camera
正在使用的应用；安装器不会启动相机或重启 Robot/Tool/Teleop。

```bash
cd "$HOME/apex_camera_package_1.0.2_test1031_deb"
sha256sum -c SHA256SUMS
# 已安装时先停止；首次安装跳过不存在的 unit。
for unit in apex-camera.service apex-camera-docker.service apex-camera-health.service; do
  if systemctl cat "$unit" >/dev/null 2>&1; then sudo systemctl stop "$unit"; fi
done
sudo apt install ./Apex-cam_v1.0.2t_jazzy_arm64_test1031.deb
sudo /opt/kernelmind/apex_camera/bin/camera-select-executor docker
sudo systemctl start apex-camera-docker.service
sudo systemctl status apex-camera-docker.service --no-pager -l
```

升级保留 `/etc/apex/camera-runtime.json` 中既有同平台环境选择；首次安装使用包内默认引用。
需要换环境时停止 Camera，编辑该文件的 image，再选择 Docker/启动。确认 recording_parent
是实际录像目录的明确祖先；新路径超出范围时先停止再重新准备挂载，不会静默写到其他目录。
用户配置和账号在普通卸载时保留。回滚应用时停止 Camera 后安装上一版已验证、支持本交付
边界的 Deb，保留环境选择和独立配置；不要将旧的“镜像自带应用”交付包当作直接回滚包。

最终实机验收：四路预览/重连，应用配置，开始/停止录制并检查 MCAP，停止/重启 Camera。
失败时查看 `journalctl -u apex-camera-docker.service` 及 `docker logs apex-camera`。

## 仅在环境缺其他系统依赖时补环境

jsonschema 已由 Deb 提供，不需要执行本节来补这个模块。
以下示例用旧 Thor 镜像作为基础，生成独立版本 `1.0.1` 的纯环境镜像。不会修改旧镜像：

```bash
cd "$HOME/gmsl_quadcam"
sudo env CAMERA_VENDOR_IMAGE=teleoperation-apex-camera:1.0.0-thor-cuda13 \
  APEX_RUNTIME_IMAGE_TAR_OUT="$HOME/teleoperation-apex-camera_1.0.1_thor_cuda13_jazzy_arm64.tar" \
  bash packaging/build_camera_environment.sh n1100 1.0.1
```

随后将构建/安装配置的 CAMERA_IMAGE/image 选择为
`teleoperation-apex-camera:1.0.1-thor-cuda13`。Orin 对应 `orin` 参数和 CUDA12 基础镜像。
环境已有同名镜像或 tar 时拒绝覆盖。补依赖依然需要配置的软件源，不能视为完全离线构建。

## 本次源码验证记录

现有回归测试：439 passed，79 skipped；Python 解析和 Bash 语法检查通过。
新增覆盖应用只读挂载、旧镜像入口覆盖、环境独立版本、实际 Deb 解包及两次应用升级。
未执行真实 ARM64/NVIDIA 打包、安装或采集/录制；这些由最终实机验证确认。
