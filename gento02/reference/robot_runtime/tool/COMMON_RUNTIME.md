> 2026-10-31：能力声明与 namespace 后续改造见 [TOOL_CAPABILITIES_NAMESPACE.md](TOOL_CAPABILITIES_NAMESPACE.md)，本批默认版本为 1.1.7.92。

> 2026-10-31：本分支已切换为独立 Tool 配置，以下旧版 Core 选择说明仅作为历史基线。
> 启动入口、互斥与前端元数据收尾见 [TOOL_CONFIG_CLOSURE.md](TOOL_CONFIG_CLOSURE.md)。
> 当前配置、迁移、接口和打包说明见 [TOOL_CONFIG_DECOUPLING.md](TOOL_CONFIG_DECOUPLING.md)。
> 新包要求更新后的 Core schema v3，默认构建版本为 1.1.7.92。

# Apex Tool 1.1.7.91：原 Core / Common Runtime 适配版

## 适用范围

本包仅适用于 ARM64、Ubuntu 22.04、ROS 2 Humble 的 Common Docker 部署。
Debian 包名仍为 `gento-apex-tool`，版本为 `1.1.7.91`，不再区分 dex。
包含 DM、ZY CAN、ZY 原生 RS485、Wuji 一代/二代及 XHAND 驱动与所需供应商运行库。
不包含手套重定向程序、Core 软件、相机驱动或另一个 Runtime 镜像。

接入目标为原 Apex_Deploy 的 devel/gento 模块协议。Core 与前端文件不替换；
使用 Core 已验证的 Common 镜像 ID，保留原镜像的 Core/Tool ABI 校验。
原生驱动的构建基线为 Common Runtime 1.0.3、humble-r2、module API ABI 1。
本版补齐 Core 1.1.7.2 / Runtime 1.0.4 的 SDK 只读挂载，保留原 1.0.3 路径。
不能仅凭 Debian 版本号判断部署兼容；宿主机原生 ROS 部署须先由整机负责人迁移 Common。

## Runtime 1.0.3 / 1.0.4 配套

| Core 的 SDK 所有权 | Tool 行为 |
| --- | --- |
| 原 1.0.3 配套，SDK 在 Runtime 中 | 不挂载 Core SDK，沿用旧启动路径 |
| 新 1.0.4 配套，SDK 属于所选 Core release | 预检 release/sdk 并只读挂载到 /opt/kernelmind/apex/sdk |

预检不加载 SDK、不连接控制器：检查清单的所有权、版本/ABI、允许文件、ARM64 ELF 与 SHA256，
拒绝缺失、错配、额外 SDK 资源或符号链接。容器仍使用原始 Runtime 入口，由其完成实际 SDK
版本、符号和所有权配套校验；不使用宿主全局库，不跳过门禁，不替换 Core 文件。
Core 选 None 时仍无驱动待机，不因缺少 SDK 文件而访问设备或启动容器。

不要把 Core1.1.7.2 与旧 Runtime1.0.3 混配，也不要单换 Runtime1.0.4 而保留旧 Core。
Tool 读取 Core 提供的不可变镜像 ID；tool-manifest 的 runtime 字段保留原生二进制构建基线，
不是将运行镜像固定为1.0.3。真实1.0.4镜像安装及现场整栈尚待专项验收。

## 与原前端的关系

原前端的 Tool 启动、停止、重启、状态和日志仍通过既有模块接口调用。
Tool 安装 `/etc/apex/modules.d/tool.yaml` 和自己的 `apex-tool-overlay.service`，
该服务管理独立的 `apex-tool-module` 容器；不改 Core Compose，也不管理机器人/遥操容器。
进程健康只表示容器在运行，不能代替手部通信、反馈新鲜度或动作验收。

默认 `tool_type: core`：DM / ZY / Wuji / None 跟随 Core **已应用**配置，原下拉框继续有效。
Core 中未应用的候选修改不会被提前使用。Wuji 一代自动采用直连。
bridge/direct 由 Tool 自己的安装菜单选择；direct DM/ZY 的接口与总线参数仍由 Tool YAML 管理。

新末端 `xhand`、`wuji2`、`zy_rs485` 不在旧 Core 的枚举中，只通过 Tool 菜单选择。
选择后原下拉框不会显示新末端名称，也不用于切换这些新类型；不要把旧显示项当作实际驱动。
Core 的 `None` 仍禁止末端驱动，Tool 仅保持待机，不启动容器或访问设备，避免触发 Core 的失败回退。
需要恢复旧下拉框控制时将本地选择改回 `core`。
不承诺不改前端即可增加新选项。Tool 日志首行打印实际类型、通信方式、配置来源和 Core revision。

## 安装与切换

确认手部无夹持物、现场安全、停止 Tool 后安装。安装可能停止旧 Tool，不会自动启动新驱动，
不会启停机器人或遥操。安装会在无网络、无设备访问的 Common 容器内安装随包的 Wuji2 Python wheel，
不向宿主机安装 ROS 或供应商 SDK，不自动下载库。原 Common 镜像须已由 Core 正确加载。

```bash
sudo apt install ./gento-apex-tool_1.1.7.91_humble_arm64.deb
```

交互安装先选 bridge/direct，直连下可选跟随 Core、XHAND、Wuji2 或 ZY RS485。
DM/ZY 的具体类型由原前端选择并按原安全流程应用，不写入 Core 不认识的新值。
非交互安装例（仅保存选择，不启动）：

```bash
sudo env DEBIAN_FRONTEND=noninteractive APEX_TOOL_PROFILE=xhand APEX_TOOL_TRANSPORT=direct \
  apt install ./gento-apex-tool_1.1.7.91_humble_arm64.deb
```

再次打开 Tool 菜单：

```bash
sudo /opt/kernelmind/apex_tool/libexec/configure_tool.py
```

选择保存在 `/etc/apex/tool-selection.yaml`；设备参数在
`/opt/kernelmind/apex_tool/install/share/apex_tool/config/`，升级保留配置。
只读检查选择与 Core 契约，不启动 Docker 或设备：

```bash
sudo /opt/kernelmind/apex_tool/libexec/tool_runtime.py check
```

安全确认后由原前端启动 Tool。改配置后只重启 Tool；切勿为此启停机械臂或遥操。
安装只刷新 udev 规则，不主动重枚举设备；首次设备权限未生效时需按现场流程重新连接设备。

## 通信与安全

- DM direct：can0/can1，默认 1M/5M CAN FD；ZY CAN direct：按原 ZY YAML。
  预检拒绝接管已经 UP 的物理 CAN；停止只回收本次 Tool 自己抬起的接口，不发送 CAN 控制帧。
- ZY RS485：默认左 ttysWK1/ID8、右 ttysWK3/ID9、115200/8N1、自定义协议；正式使用无需辅助 USB。
  单手必须在 `zy_gripper_rs485.yaml` 禁用未连接侧。
- XHAND：USB 转串口自动识别左右；保留现有双手支持、线性开合、拇指延后及输入恢复保护。
  启动后先松开再按下；新增/重插适配器需要安全确认后重启 Tool 重新映射设备。
- Wuji：一代 USB、二代 Ethernet；各自使能、模式及反馈语义见随包 WUJI2.md/现有配置。
- 此包不自动重启故障退出的手部驱动，不启动任何机械臂服务；安装或编译不是运动授权。

## 升级、回退与验证边界

1.1.7.91 高于原 Host 1.0.7.x，但低于同事 Common 2.0.0 和内部候选 2.0.1。
已装 2.x 的 Common 机器安装本包属于版本降级，应备份配置并由维护人员明确确认，不能自动强制降级。
旧 Core 固定 Compose 的 `apex-tool` 容器必须先停止；新包拒绝与它并行运行，不擅自删除或停止它。
新容器不属于 Core 固定 Compose project，避免 Core 恢复流程启动错误驱动；
Core 整栈停止/重启会通过 systemd PartOf 停止/重启 Tool。现场仍须验证整栈恢复与配置回退流程。

本版的构建、自动化契约测试与现场 Docker/硬件验收分开记录。
安装到实际 Common 系统后的启停、配置应用/回退、设备权限、各末端新反馈与双手长期运行需要现场验收。
既往 Host 驱动实测记录不等于本版容器部署已经完成动作验收。
