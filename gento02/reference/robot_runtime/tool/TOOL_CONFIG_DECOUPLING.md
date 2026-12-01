> 2026-10-31：能力声明与 namespace 后续改造见 [TOOL_CAPABILITIES_NAMESPACE.md](TOOL_CAPABILITIES_NAMESPACE.md)，本批默认版本为 1.1.7.92。

# Tool 独立配置交付与测试说明（2026-10-31）

后续前三项收尾见 [启动入口、互斥与前端元数据交付说明](TOOL_CONFIG_CLOSURE.md)。

Tool 分支：`Apex_Tools/feat/guiguo1031/tool-config-decoupling`，从 `docker-1.1.7` 创建。
Tool 解耦、收尾、能力声明与 namespace 改造合并为相对 `1.1.7.91` 的一个提交，统一发布为 `1.1.7.92`。Core、Frontend 需配套更新。

## 配置归属

| 内容 | 归属和路径 |
| --- | --- |
| 工具类型、bridge/direct、各驱动参数 | Tool：`~/.tj_config/apex-tool/config.yaml` |
| 已应用的 Tool 参数与公开类型 | Tool：`~/.tj_config/apex-tool/generated/current/` |
| 独立版本、历史、迁移回执 | Tool：`~/.tj_config/apex-tool/state.json`、`history/`、`migration-receipt.json` |
| 出厂参数 | Tool：`/opt/kernelmind/apex_tool/install/share/apex_tool/config/` |
| 类型/参数接口 | `/api/v1/modules/tool/config` 及其 schema、validate、apply-readiness、apply、history、rollback、runtime 子接口 |
| 公共 ROS、机器人、遥操配置 | Core schema v3；Tool 只读已应用的 Core 运行环境和 Common Runtime 合同 |
| 机器人工具负载/惯量 `robot_control.tool_parameters` | 仍由 Robot/Core 管理，不属于末端驱动参数 |

支持 `none`、DM、ZY CAN、Wuji/WujiHand、Wuji2、XHAND、ZY RS485。后四类要求 direct。
`/etc/apex/tool-selection.yaml` 仅保留为旧包迁移输入；新版本正常运行不再跟随 Core 的 `APEX_TOOL_TYPE`。

配置根目录统一为部署用户的 `~/.tj_config/apex-tool/`，安装器完整迁移旧 `/etc/apex/tool/` 并保留兼容链接；revision、current、候选和历史不变。
配套 Core 为 Backend/Teleop 只读挂载该目录的 `generated/` 到 `/run/apex-tool-config`，通过 `APEX_TOOL_RUNTIME_FILE` 读取已应用的公共上下文。Core 安装器只预建挂载父目录，不初始化 Tool 参数或启动驱动。

Tool 继续运行在原有 ARM64/Humble Common Runtime 容器内，不改为宿主原生 ROS。
每次启动分别固定 Core 和 Tool 的已应用版本，驱动只读取 Tool 生成的参数。
DM bridge/direct、ZY bridge/direct、RS485、Wuji、Wuji2、XHAND、CAN 总线参数均由 Tool 生成。
Wuji2 home pose JSON 随对应参数版本复制，避免相对路径失效。

Core 删除 `deployment.tool_type`、`tools.dm`、DM YAML 渲染及安装选项。
旧 Core 写接口收到这些字段返回 422 `config_owner_moved`，指向新接口，混合请求不部分保存。
Core 的遥操作启动和机器人握手只读取 Tool 发布的已应用类型；未安装 Tool 时为 `none`。
Core 不自动启动 Tool。Tool 应用后也不自动启动遥操作。

## 迁移与应用

1. Core schema v1/v2 升级到 v3 前归档实际配置、状态、历史和已应用运行文件。
   路径为 Core 配置目录下 `migrations/core-config-v1/` 或 `migrations/core-config-v2/`。
2. Tool 首次初始化优先导入旧 Core **已应用**的工具类型和 DM 参数，再保留旧 Tool conffile 的 direct/extra 选择。
   旧 Core 为 `none` 时不会因旧 XHAND/Wuji2 选择而自动重新启用。
3. 未应用的 Core 修改仅归档并写入回执，不自动激活；其他 Robot/Core 待应用修改继续保留。
4. 已有独立 Tool 配置优先，重装/升级不覆盖。首次全新安装默认为 `none`。
5. 保存只产生 Tool 候选版本；应用需显式确认且遥操作已停止。
   Tool 已停止时只切换配置，不启动驱动；运行时只重启 Tool。
6. 应用失败恢复上一个已应用链接并停止 Tool，不自动再次启动旧配置。若停止失败，接口明确报告，需人工检查设备。
7. 回滚生成新的待应用版本，仍需单独应用。revision 冲突返回 409；并发读取等待写操作，竞争写入返回冲突。

`runtime` 的 `feedback_verified=false` 明确表示“容器运行”不等于硬件反馈正常。
Tool 配置仍由部署用户持有；受信任的包内 provider 在数据操作时降有效 UID，仅固定服务操作临时恢复 root。
注册文件位于 root 所有的 `/usr/share/apex/module-config/tool/manifest.json`，通过已有 Core 通用网关调用。

## 打包与安装顺序

需要一并交付本次更新的 Core、Tool、Frontend。Camera 包沿用上一批相机解耦版本。
Tool 构建入口为 `Apex_Tools/debian/build_arm64_deb.sh`，默认版本升为 `1.1.7.92`。
Apex_Deploy 的旧 `--package tool` 入口已停用，`all` 仅构建 Core。

```bash
cd ~/Apex_Tools
git branch --show-current   # feat/guiguo1031/tool-config-decoupling
bash debian/build_arm64_deb.sh
```

Wuji/XHAND ARM64 SDK 原始包与 Wuji 二代固定版本 wheel 已保存于 `vendor/sdk/`，默认自动校验、解压。沿用 ARM64、Ubuntu 22.04、Humble 与固定 SDK/离线 wheel 校验，覆盖路径见 [打包说明](debian/README.md)。
构建会验证新增配置测试、注册清单以及实际 Deb 的 payload。
输出：`package_out/gento-apex-tool_1.1.7.92_humble_arm64.deb`。
旧 build/stage 已存在时请使用新构建目录或版本，不复用旧 Tool install。Thor/Jazzy 宿主使用 `bash debian/build_thor_deb.sh` 复用已加载的 Runtime 1.0.4 构建。

1. 停止遥操作和 Tool。升级前记录当前工具类型、通信方式和关键设备参数。
2. 按 Core 现有正式流程构建/安装新版 Core，并确认生成的 `runtime.env` 为 schema 3。
   Core 的 `apex_backend` 需要清理旧增量 install，避免相机旧适配文件残留；无需重建 Runtime Image。
3. 安装新版 Tool。preinst 检查 Core schema v3、遥操作已停止，再停止旧 Tool；postinst 迁移且不启动驱动。
4. 前端 `npm ci && npm run build`，通过现有发布流程部署。
5. 前端配置页有“系统配置 / 相机配置 / 工具配置”三个入口。工具页按所选类型展示对应参数。
6. 核对迁移内容，必要时保存、应用，然后手动启动 Tool，确认反馈后手动启动遥操作。

只更新 Tool、不更新 Core/Frontend，不能使用新配置链路。Tool preinst/启动合同会拒绝旧 Core schema。
独立配置和历史为运行数据，不随卸载或 purge 删除；出厂 conffile 仍按原包规则保留。

## 手工验收

- 更新前有已应用 DM 参数和未应用 ZY 选择：迁移后仍是 DM，参数不丢失，ZY 仅归档。
- fresh install：none，不启动容器、不打开设备；Core 菜单无 Tool 和 Camera 选项。
- 切换 DM bridge/direct、ZY CAN/RS485，确认实际 launch 参数、设备映射和 CAN 设置来自 Tool 当前版本。
- XHAND / Wuji / Wuji2：确认参数、序列号、home pose、使能与停止行为符合现有驱动要求。
- 保存不影响运行；Tool 停止时应用不启动；遥操作运行时应用返回 423。
- 启动失败、配置回滚、并发保存、服务重启后 revision 关系保持正确。
- 机器人握手 tool_type 取 Tool 的 applied 版本，不取候选版本或 Core 旧 env。
- 修改 Core 公共 ROS 参数通过注册关系提示/重启 Tool；先停止遥操作。
- Camera 设置、录像、预览重连及原 Robot/Teleop 配置正常。

## 解耦实施阶段验证记录

以下为整合发布前的历史结果；1.1.7.92 使用随仓库真实 SDK 的验证见 [发布说明](RELEASE_1.1.7.92.md)。

- Core Backend：475 passed、8 skipped。
- Core 打包回归：237 passed、26 skipped。
- Tool Python/配置/包合同回归：281 passed、30 skipped；包含 21 项新增配置服务测试。
- 前端：TypeScript 检查、Vite 生产构建通过；Shell 语法和 diff 空白检查通过。
- Tool 跳过项为缺少私有 SDK 的内容测试和未提供的历史 Core fixture；其他项目跳过项沿用各测试的环境前提。

测试不连接末端设备、不执行真实电机使能、不安装正式 Deb。
真实 ARM64 全量驱动编译、完整 Deb 安装以及硬件联调由打包测试阶段完成。
涉及私有 XHAND/Wuji SDK 的包内容测试，在未提供真实 SDK 时明确跳过，不伪造 SDK 验证通过。
