# Apex Unified Backend API v1

**2026-11-03 配置解耦版本：** Core 当前 schema 为 3，Camera/Tool 使用独立 Provider。
新增接口、完整请求/响应、鉴权、状态与前端适配见
[Camera 和 Tool 配置解耦前端 API](APEX_MODULE_CONFIG_FRONTEND_API.md)。
本文后续历史段落中的统一 Camera/Tool 参数示例不适用于该版本；以新说明及设备实时 schema 为准。

模块启动、失败提示、状态更新与日志页的前端适配见
[模块控制前端 API 对接说明](MODULE_CONTROL_FRONTEND_API.md)。

Common Runtime machine-readable identity is documented in
[API_UPDATE_20261010_common_runtime_identity.md](api_updates/API_UPDATE_20261010_common_runtime_identity.md).
For newly built Humble Common Runtime images, `/etc/apex-runtime-manifest.json`
(schema 3) includes `runtime_version` alongside `runtime_abi`. Image labels
`com.kernelmind.apex.runtime-version` / `com.kernelmind.apex.runtime-abi` and
image environment `APEX_RUNTIME_VERSION` / `APEX_RUNTIME_ABI` must agree with
the requested build identity. This is a local artifact metadata contract;
Backend HTTP routes and the existing release version remain unchanged.

统一配置接口、JSON Schema、错误契约和前端接入流程详见
[APEX_CONFIG_INTEGRATION.md](APEX_CONFIG_INTEGRATION.md)。简版交接说明保留在
[APEX_CONFIG_FRONTEND_HANDOFF.md](APEX_CONFIG_FRONTEND_HANDOFF.md)。
本次客户现场安全发布的增量契约见
[API_UPDATE_20260910_config_safety_mvp.md](api_updates/API_UPDATE_20260910_config_safety_mvp.md)；
token 回退开关见
[API_UPDATE_20260910_unsecured_config_writes_switch.md](api_updates/API_UPDATE_20260910_unsecured_config_writes_switch.md)；
本 hotfix 的 CORS 与 Pro Robot IP 默认值见
[API_UPDATE_20260911_cors_and_pro_robot_ip_defaults.md](api_updates/API_UPDATE_20260911_cors_and_pro_robot_ip_defaults.md)；
Docker Backend 动态存储挂载修复见
[API_UPDATE_20260911_dynamic_backend_bag_mount.md](api_updates/API_UPDATE_20260911_dynamic_backend_bag_mount.md)；
tj_config 的 Bag 存储路径字段见
[API_UPDATE_20260911_tj_config_bag_storage_root.md](api_updates/API_UPDATE_20260911_tj_config_bag_storage_root.md)；
Host/Container 路径、安全默认值和相机槽位更新见
[API_UPDATE_20260911_runtime_paths_security_camera_slots.md](api_updates/API_UPDATE_20260911_runtime_paths_security_camera_slots.md)；
六模块 Docker Compose 运行时语义见
[API_UPDATE_20260911_docker_module_runtime.md](api_updates/API_UPDATE_20260911_docker_module_runtime.md)；
Beta runtime/revision/DDS apply 闭环见
[API_UPDATE_20260914_beta_runtime_revision_dds.md](api_updates/API_UPDATE_20260914_beta_runtime_revision_dds.md)；
Pro 录制话题白名单见
[API_UPDATE_20260915_pro_recording_topic_whitelist.md](api_updates/API_UPDATE_20260915_pro_recording_topic_whitelist.md)；
user stand 派生几何预览合同见
[API_UPDATE_20260920_user_stand_derived_geometry.md](api_updates/API_UPDATE_20260920_user_stand_derived_geometry.md)；
`backend_connect` 的 user stand 显示宽度字段见
[API_UPDATE_20260920_backend_connect_stand_geometry.md](api_updates/API_UPDATE_20260920_backend_connect_stand_geometry.md)；
停止容器的 health 状态归一化见
[API_UPDATE_20260920_module_status_stopped_health.md](api_updates/API_UPDATE_20260920_module_status_stopped_health.md)；
统一模块执行器与独立健康接口见
[API_UPDATE_20261009_unified_module_executor.md](api_updates/API_UPDATE_20261009_unified_module_executor.md)。

Backend 启动/readiness 与控制 socket 重连语义见
[API_UPDATE_20261010_backend_boot_readiness.md](api_updates/API_UPDATE_20261010_backend_boot_readiness.md)。
录制启动失败传播见
[API_UPDATE_20261013_recording_start_failure_propagation.md](api_updates/API_UPDATE_20261013_recording_start_failure_propagation.md)。
模块容器创建前的日志订阅语义见
[API_UPDATE_20261014_module_log_precreate.md](api_updates/API_UPDATE_20261014_module_log_precreate.md)。
日志 stdout/stderr、重启及断开清理的修复见
[API_UPDATE_20261014_module_log_output_lifecycle.md](api_updates/API_UPDATE_20261014_module_log_output_lifecycle.md)
（源码已实现；具体正式包部署与原上位机验收结果以发布 checkpoint 为准）。

模块启停锁范围修复见
[API_UPDATE_20261014_module_lifecycle_lock_scope.md](api_updates/API_UPDATE_20261014_module_lifecycle_lock_scope.md)
（源码已实现并隔离验证，实际部署/原UI验收以发布checkpoint为准；保留同步成功/失败语义和退出等待）。

默认地址：`http://<robot-host>:8080`

dnsmasq停止使用SIGTERM，使正常退出为0并按实际状态返回stopped；不修改其他ROS模块的SIGINT或优雅退出等待。
接口与错误语义见 [API_UPDATE_20261014_dnsmasq_graceful_stop.md](api_updates/API_UPDATE_20261014_dnsmasq_graceful_stop.md)。

后端是系统唯一 HTTP/WebSocket 入口，负责：

- 通过 `apexctl` 管理 `camera`、`dnsmasq`、`robot`、`teleop`、`tool` 等通用
  模块；模块实际由 systemd 或 Docker Compose 执行不属于公共 API 合同
- 查询模块状态、启动、停止、重启、读取日志
- 推送模块状态、日志、系统事件和 ROS topic 数据
- 维护 Control 状态，并在 Teleop 启动前做 Robot 容器状态安全校验

调试页面：

- Swagger UI：`GET /docs`
- OpenAPI JSON：`GET /openapi.json`

本文档中的返回值已通过 `Apex_Deploy/UI_node/apex_backend/test/test_api_smoke.py`
冒烟调用覆盖。冒烟测试使用 fake backend，不会真实启停机器人容器。

## 客户现场配置安全基线

当前版本面向受信任、隔离的现场局域网。配置读取与 validate 可匿名调用；
`PATCH /api/v1/config`、`POST /api/v1/config/apply` 和
`POST /api/v1/config/rollback` 默认不要求 token，Schema 返回
`security_mode=unsecured`。如需切换到 token 模式，显式设置
`APEX_CONFIG_ALLOW_UNSECURED_WRITES=0`，并由前端为三个写接口携带
`X-Apex-Config-Token`。安装脚本仍生成设备级 64 位 hex token，并以
`root:<安装用户组> 0640` 保存 `/etc/apex/apex.env`。token 缺失或格式非法时
token 模式关闭全部配置写入，Schema 返回 `security_mode=writes-disabled`。

配置请求体默认上限为 256 KiB；写操作在单 Backend 进程内串行化。可通过
`APEX_CORS_ALLOWED_ORIGINS` 配置允许的前端 Origin；当前现场版本默认 `*`，且不
允许 Cookie credentials。部署到非隔离网络时必须改为准确 Origin 白名单。

Robot、Teleop 或 Tool 配置应用前，前端先调用
`GET /api/v1/config/apply-readiness`。Backend 在真正 apply 时再次核验：Robot
mode、joint input、IK input 均为 0，Go Home/回放未运行，关节速度反馈未过期，
且所有关节连续至少 1 秒低于默认 0.02 rad/s；Tool 参数则要求 Tool service
已停止。不满足时返回 `423 robot_busy`，不会激活配置或重启模块。

HTTP 明文 token 不适用于互联网或不可信网络。后续平台化必须增加 TLS、用户
身份、角色权限、设备凭据轮换和审计；这些不属于当前局域网 MVP。

统一配置的 `camera.slots` 固定包含 `head_left`、`head_right`、`wrist_left`、
`wrist_right`。每路 `enabled=false` 会生成 `source:none` 以关闭该相机，
`flip_180` 映射 GMSL `flip_method`；至少保留一路启用。重新启用时 Backend 不写
具体 source，由安装配置恢复 CSI/V4L2 设备绑定。旧配置缺失该字段时按已安装的
Robot 平台与腕部相机类型补齐翻转默认值，不覆盖已有客户值。

统一配置当前存放在 `~/.tj_config/apex-core`。active `runtime.env` 是运行时配置
权威源；涉及 Backend 的 apply 会在新进程完成 ROS state 与 TopicBridge 初始化后
才确认整个 revision。Pro 录制白名单字段为
`recording.pro.allowed_topics` 和 `recording.pro.global_topics`，后者必须是前者子集，
修改后重建 Teleop 并加载 revision 专属 `recording_playback.yaml`。

涉及 Backend 的 `POST /api/v1/config/apply` 在返回成功并安排自身重启前，
同步准备 candidate 的录像目录共享权限。固定的文件系统初始化 unit 可以创建
setgid 目录；长期运行的 host-control 仍保留 `RestrictSUIDSGID=true`。
准备失败返回现有 `503 apply_failed`，其中 `failed[].stage=storage_prepare`，
恢复上一 applied runtime，保留已保存的待应用配置，不安排 Backend 重启。
接口、请求、成功响应及日志协议不变；HTTP 200 中 deferred Backend 仍须等新进程
确认 revision 后才算完成。完整契约与源码/现场验证边界见
[`API_UPDATE_20261014_config_apply_storage_preflight.md`](api_updates/API_UPDATE_20261014_config_apply_storage_preflight.md)。

`GET /api/v1/config` 和 `POST /api/v1/config/validate` 在 `data.derived_geometry.stand`
返回 Pro 支架的只读派生几何。`joint1_axis_distance_m` 是
`deployment.stand.shoulder_width_m` 的明确语义别名，
`arm_mount_center_distance_m` 是左右 Base 安装参考中心距离，供 3D 预览使用。
派生值不持久化，不能出现在 PATCH 请求中，也不替代 Robot/Teleop/QP
使用的 Joint1 轴心距。`validate` 始终基于请求合并后的 candidate
配置计算，因此未保存的 user stand 草稿也可实时预览。

## 模块定义

| 模块 ID | 名称 | Compose service | 兼容 `service` 字段 | 说明 |
|---|---|---|---|---|
| `camera` | Camera | 由 Camera manifest 定义 | `apex-camera.service` | 可选的 Camera 包生命周期槽 |
| `dnsmasq` | DNSMasq DHCP | `dnsmasq` | `apex-dnsmasq.service` | 为机器人侧网络自动分配 IP |
| `robot` | Robot Control | `robot` | `apex-robot.service` | Robot control and robot state publisher |
| `teleop` | Teleop + Replay | `teleop` | `apex-teleop.service` | Teleop, IK, planner, command mux and replay |
| `tool` | Tool | `tool` | `apex-tool.service` | 末端工具模块，按 `APEX_TOOL_TYPE` 启动 |

模块接口返回中必须满足：

```text
data.service == data.status.service == 模块定义中的兼容 service 字段
```

`service` 为前端兼容字段，不保证宿主存在同名 unit。模块包可在
`/etc/apex/modules.d/<name>.yaml` 声明 `execution.type=systemd` 或
`execution.type=docker_compose`；前端和 Backend 路由不随执行后端改变。
没有 manifest 的 Core legacy 模块继续走原有固定 Compose/native 兼容路径，不猜测迁移。
Gento Humble 的 Camera 1.3.0 接入由 Core 安装 manifest、systemd unit 和配置
launcher；Camera 实现仍由独立 Deb 交付。服务使用 Core 部署账户，加载统一
配置后调用 Camera 自身启动入口。Pro 保留原先由 Camera 包提供接入文件的约定。
两者均通过相同的通用 executor 调用，Core 不包含 Camera 节点或 Camera Compose 服务。
详见 [Gento 原生 Camera 接入](api_updates/API_UPDATE_20261015_gento_native_camera_core_adapter.md)。

Manifest 必须包含合法 `name` 和 `execution`；systemd 要求 `unit`，Compose 要求
绝对 `compose_file` 和合法 `service`。未知类型、缺失字段和相对路径均拒绝执行。
可选 `required_paths` 为执行宿主上的绝对路径列表；缺失时状态为
`not_installed`，start/restart 被拒绝，stop 仍可用于停止已有进程。
可选健康检查仅接受绝对可执行文件路径：

```yaml
health:
  type: command
  command: /opt/kernelmind/example/bin/example-health
```

该路径作为单个 argv 执行，不经过 shell。DDS 环境仍由 `/etc/apex/apex.env` 统一
提供，`apexctl` 不重写 DDS 选择。

### Tool 模块配置

`tool` 模块由 Compose `tool` 服务启动，前端只需要按模块接口管理它。
Tool 内部 launch 由独立 `apex_tool` 包维护；`apex_backend` 不包含
DM/ZY/Wuji 的具体 launch 文件。

运行时读取 `/etc/apex/apex.env`：

| 配置项 | 可选值 / 示例 | 说明 |
|---|---|---|
| `APEX_TOOL_TYPE` | `dm` / `zy` / `wuji` / `none` | 当前末端工具类型 |

各类型对应启动行为：

| `APEX_TOOL_TYPE` | 启动行为 |
|---|---|
| `dm` | `apex_tool` 启动 DM gripper |
| `zy` | `apex_tool` 启动 ZY gripper |
| `wuji` / `wujihand` | `apex_tool` 启动 `hand_right` 和 `hand_left` 两个 Wuji hand |
| `none` | 不启动夹爪或灵巧手节点，service 保持 no-op active |

Wuji serial 默认值在 `apex_tool/launch/tool_wuji.launch.py` 中定义，不写入
`/etc/apex/apex.env`。如需更改 tool 内部启动逻辑，应修改 `tools`
submodule，而不是 `apex_backend`。

`tool` 不依赖 `robot`、`teleop`、`camera`、`dnsmasq` 的模块接口状态；前端可以独立 start/stop/restart。

## 通用格式

成功：

```json
{
  "ok": true,
  "data": {}
}
```

失败：

```json
{
  "detail": "error message"
}
```

未知模块：

```json
{
  "detail": "\"Unknown module 'xxx'\""
}
```

Teleop 依赖未满足时返回 `409 Conflict`：

```json
{
  "detail": {
    "message": "Teleop start rejected",
    "reason": "Robot Control service is not active",
    "robot": {},
    "control": {}
  }
}
```

## 数据结构

### ModuleStatus

```json
{
  "id": "robot",
  "name": "Robot Control",
  "description": "Marvin ROS control and robot state publisher.",
  "service": "apex-robot.service",
  "state": "running",
  "load_state": "loaded",
  "unit_file_state": "compose",
  "active_state": "active",
  "sub_state": "running",
  "result": "success",
  "exec_main_pid": 1234,
  "exec_main_status": 0,
  "fragment_path": "/usr/local/share/apex/stack/compose.humble.yaml",
  "active_enter_timestamp": "Mon 2026-06-15 20:00:00 CST",
  "inactive_enter_timestamp": "",
  "state_change_timestamp": "Mon 2026-06-15 20:00:00 CST",
  "healthy": true,
  "error": false,
  "runtime": "docker-compose",
  "runtime_service": "robot",
  "container_name": "apex-robot",
  "container_health": "healthy"
}
```

`state` 是公共生命周期状态，取值为 `not_installed`、`disabled`、`stopped`、
`starting`、`running`、`stopping`、`degraded`、`failed`、`unknown`。旧字段继续保留
以兼容现有前端。Manifest 模块的 `healthy` 在 status 中为 `null`；健康必须通过
独立 health 接口查询，不从 systemd active 或容器 running 推断。

旧固定 Compose 兼容路径中，`healthy=true` 表示容器正在运行且 healthcheck 未处于 `starting/unhealthy`。
只有 `State.Running=true` 时 `container_health` 才有当前语义。停止容器统一返回
`active_state=inactive`、`sub_state=exited`、`healthy=false` 和
`container_health=null`；退出码 `0` 为 `result=success,error=false`，非零退出码为
`result=exit-code,error=true`。Docker 保留的旧 `State.Health.Status` 不会覆盖停止语义。

### ControlStatus

```json
{
  "control_ready": true,
  "control_error": false,
  "control_error_message": "",
  "arm_state": [0, 0],
  "arm_state_age_sec": 0.1,
  "control_state_healthy": true,
  "control_state_recovery_count": 0,
  "control_state_last_recovery_reason": "",
  "current_mode": 0,
  "speed_factor": 1.0,
  "current_input_mode": 1,
  "current_input_mode_name": "teleop",
  "current_ik_input_source": 1,
  "current_ik_input_source_name": "vr",
  "base_mode": 0,
  "base_mode_name": "no_base"
}
```

`control_ready` 在 `/tj/control/set_ready` 成功后会置为 `true`。Backend 从 `/tj/info/robot_state` 更新机器人控制状态；Teleop 启动校验不检查该状态。

Backend 对 `info/robot_state` 和 `info/arm_state` 使用 KeepLast(1) / Best Effort
订阅，只消费最新控制状态。Robot 服务重启后，如果 ROS 图中已经重新发现状态
Publisher、但连续 2 秒没有收到状态回调，状态 watchdog 会自动销毁并重建这两条
订阅，不需要重启 Backend。Robot 关闭且没有 Publisher 时不会反复重建。

- `control_state_healthy`：最近 2 秒内是否收到控制状态；
- `control_state_recovery_count`：Backend 启动后自动重建订阅的累计次数；
- `control_state_last_recovery_reason`：最近一次自动恢复原因。

可通过环境变量调整：`APEX_CONTROL_STATE_STALE_SEC`、
`APEX_CONTROL_STATE_WATCHDOG_PERIOD_SEC`、
`APEX_CONTROL_STATE_RECOVERY_COOLDOWN_SEC` 和
`APEX_CONTROL_STATE_STARTUP_GRACE_SEC`。

## 连接接口

### POST /api/v1/backend_connect

前端连接后端时调用的握手接口，返回后端信息和当前机器人配置。请求体可选，用于上报客户端信息，但客户端信息不会在响应中回显。

请求体（可选）：

```json
{
  "client_id": "apex-ui",
  "client_name": "apex",
  "client_version": "0.1.0",
  "capabilities": {"topics_ws": true}
}
```

返回：

```json
{
  "ok": true,
  "data": {
    "connected": true,
    "backend": {
      "name": "apex_backend",
      "api_version": "v1",
      "server_time_sec": 1782963962.234455
    },
    "robot": {
      "robot_type": "pro_m6s_696_new",
      "controller_version": null,
      "controller_version_text": "unknown",
      "stamp_ns": null,
      "age_sec": null,
      "received": true,
      "robot_platform": "pro",
      "robot_model": "pro_m6s_696_new",
      "base_model": "new",
      "arm_model": "m6s_696",
      "stand_shoulder_width_m": 0.401,
      "stand_arm_mount_center_distance_m": 0.0520001,
      "stand_height_m": 1.121,
      "stand_options": ["legacy", "new", "m6stand", "m6litestand", "user"],
      "tool_type": "dm",
      "teleop_mode": "controller"
    }
  }
}
```

`robot_platform`/`compute_platform`/`robot_model`/`base_model`/`arm_model`/`tool_type`/`teleop_mode` 来自统一配置与安装期部署值（见 [Docker Compose 部署](#docker-compose-部署)）。`user` 支架还会读取 `APEX_STAND_SHOULDER_WIDTH_M` 和 `APEX_STAND_HEIGHT_M`；前者是左右一轴中心距离，后者是地面到一轴中心高度，单位均为 m。`stand_arm_mount_center_distance_m` 是 Backend 根据同一机器人配置推导的左右 Base 安装参考中心距，仅供 synthetic stand 显示；无法计算时为 `null`。`received` 表示 `robot_type` 已经通过配置或 `/tj/info/robot_info` topic 得到确认。

来料 URDF 中的两款固定支架分别使用 `m6stand` 和 `m6litestand`；例如
`robot_model` 为 `pro_m6s_lite_615_m6stand` 或
`pro_m6s_lite_615_m6litestand`。固定尺寸分别为 `0.443 / 1.121 m` 和
`0.4112 / 1.121 m`（肩宽/高度）。仅客户自定义支架使用 `user` 并从
`apex.env` 读取尺寸。

## 模块管理接口

### GET /api/v1/modules

查询全部模块状态。状态由模块 manifest 选择的 executor 归一化；未迁移模块继续
使用原 Docker inspect/systemd 兼容实现，字段保持向前兼容。

返回：

```json
{
  "ok": true,
  "data": [
    {
      "id": "camera",
      "name": "Camera",
      "description": "GMSL quad camera and WebRTC stream.",
      "service": "apex-camera.service",
      "load_state": "loaded",
      "unit_file_state": "compose",
      "active_state": "active",
      "sub_state": "running",
      "result": "success",
      "exec_main_pid": 1234,
      "exec_main_status": 0,
      "fragment_path": "/opt/kernelmind/apex_camera/compose/camera-compose.yaml",
      "active_enter_timestamp": "Mon 2026-06-15 20:00:00 CST",
      "inactive_enter_timestamp": "",
      "state_change_timestamp": "Mon 2026-06-15 20:00:00 CST",
      "healthy": true,
      "error": false,
      "runtime": "docker-compose",
      "runtime_service": "camera",
      "container_name": "camera",
      "container_health": "healthy"
    }
  ]
}
```

未安装 Camera 包时，`camera` 逻辑槽仍出现在列表中，其关键字段为
`state=not_installed`、`load_state=not-found`、`healthy=null`；此时 Core 不会回退到
固定 Compose Camera service，也不会生成或安装 Camera 实现。

### GET /api/v1/modules/{module_id}/status

查询单个模块状态。

示例：

```bash
curl http://localhost:8080/api/v1/modules/robot/status
```

返回：

```json
{
  "ok": true,
  "data": {
    "id": "robot",
    "name": "Robot Control",
    "description": "Marvin ROS control and robot state publisher.",
    "service": "apex-robot.service",
    "load_state": "loaded",
    "unit_file_state": "compose",
    "active_state": "active",
    "sub_state": "running",
    "result": "success",
    "exec_main_pid": 1234,
    "exec_main_status": 0,
    "fragment_path": "/usr/local/share/apex/stack/compose.humble.yaml",
    "active_enter_timestamp": "Mon 2026-06-15 20:00:00 CST",
    "inactive_enter_timestamp": "",
    "state_change_timestamp": "Mon 2026-06-15 20:00:00 CST",
    "healthy": true,
    "error": false,
    "control": {
      "control_ready": true,
      "control_error": false,
      "control_error_message": "",
      "arm_state": [0, 0],
      "arm_state_age_sec": 0.1,
      "current_mode": 0,
      "speed_factor": 1.0
    }
  }
}
```

只有 `robot` 模块会额外返回 `control`。

### POST /api/v1/modules/{module_id}/start

启动模块。

示例：

```bash
curl -X POST http://localhost:8080/api/v1/modules/camera/start
```

返回：

```json
{
  "ok": true,
  "data": {
    "action": "start",
    "module": "camera",
    "service": "apex-camera.service",
    "status": {
      "id": "camera",
      "name": "Camera",
      "description": "GMSL quad camera and WebRTC stream.",
      "service": "apex-camera.service",
      "load_state": "loaded",
      "unit_file_state": "compose",
      "active_state": "active",
      "sub_state": "running",
      "result": "success",
      "exec_main_pid": 1234,
      "exec_main_status": 0,
      "fragment_path": "/opt/kernelmind/apex_camera/compose/camera-compose.yaml",
      "active_enter_timestamp": "Mon 2026-06-15 20:00:00 CST",
      "inactive_enter_timestamp": "",
      "state_change_timestamp": "Mon 2026-06-15 20:00:00 CST",
      "healthy": true,
      "error": false
    }
  }
}
```

通过 Backend API 启动 Teleop 前必须满足：

- Compose `robot` 容器为 `active/running`
- Robot 容器未失败

Teleop 容器的启动 command 还会执行第二层 `teleop_guard`，等待
`/tj/control/set_mode`（命名空间可配置）Robot ROS 服务可用。因此通过 API 或
`sudo apexctl start teleop` 启动均不会在 Robot 控制节点不可用时进入遥操进程。

#### 模块操作错误返回（2026-11-03 源码修复）

`start/stop/restart` 保留独立模块 Provider 返回的 HTTP 状态、`detail.code`、
`detail.message` 和 `detail.blockers` 等诊断字段，并补充模块、操作、状态与日志入口。
例如 Tool 被 Teleop 门禁阻止时，HTTP 423：

```json
{
  "detail": {
    "code": "teleop_active",
    "message": "Stop Teleop before starting/restarting Tool",
    "blockers": [
      {"code": "teleop_active", "message": "Stop Teleop before changing Tool configuration"}
    ],
    "module": "tool",
    "action": "start",
    "status_url": "/api/v1/modules/tool/status",
    "logs_url": "/api/v1/modules/tool/logs?lines=80"
  }
}
```

旧控制服务仍可能返回 `detail` 字符串，或 409/423 的
`lifecycle_operation_blocked`；前端应兼容这些形式，显示 `detail.message` 或字符串本身，
不能只写入开发者控制台。`teleop_active` 可翻译为“请先停止遥操，再启动或重启 Tool”。
日志入口供用户点击后查看，不需要在每次失败时自动拉取日志。

HTTP 200 只表示操作完成及当时查询到的状态，不保证驱动随后不会退出。
前端还需检查返回的 `data.status`，继续通过 `/ws/v1/modules` 或状态 GET 更新状态；
操作后出现 `failed`、`degraded` 或 `error=true` 时提示启动后异常，并提供日志入口。
`healthy=null` 表示未提供健康结果，不能单独据此判失败。

这项修复涉及 Deb 中的 Backend、宿主生命周期执行器和控制服务脚本，需重新打包安装 Core
才能在现场生效；单独替换容器内 Python 文件不能补齐整条返回链。Tool 的现有门禁规则不变。

### POST /api/v1/modules/{module_id}/stop

停止模块。

示例：

```bash
curl -X POST http://localhost:8080/api/v1/modules/teleop/stop
```

返回：

```json
{
  "ok": true,
  "data": {
    "action": "stop",
    "module": "teleop",
    "service": "apex-teleop.service",
    "status": {
      "id": "teleop",
      "name": "Teleop + Replay",
      "description": "Teleop, IK, planner, command mux and replay nodes.",
      "service": "apex-teleop.service",
      "load_state": "loaded",
      "unit_file_state": "compose",
      "active_state": "inactive",
      "sub_state": "exited",
      "result": "success",
      "exec_main_pid": 0,
      "exec_main_status": 0,
      "fragment_path": "/usr/local/share/apex/stack/compose.humble.yaml",
      "active_enter_timestamp": "",
      "inactive_enter_timestamp": "Mon 2026-06-15 20:00:00 CST",
      "state_change_timestamp": "Mon 2026-06-15 20:00:00 CST",
      "healthy": false,
      "error": false,
      "container_health": null
    }
  }
}
```

### POST /api/v1/modules/{module_id}/restart

重启模块。

示例：

```bash
curl -X POST http://localhost:8080/api/v1/modules/robot/restart
```

返回：

```json
{
  "ok": true,
  "data": {
    "action": "restart",
    "module": "robot",
    "service": "apex-robot.service",
    "status": {
      "id": "robot",
      "name": "Robot Control",
      "description": "Marvin ROS control and robot state publisher.",
      "service": "apex-robot.service",
      "load_state": "loaded",
      "unit_file_state": "compose",
      "active_state": "active",
      "sub_state": "running",
      "result": "success",
      "exec_main_pid": 1234,
      "exec_main_status": 0,
      "fragment_path": "/usr/local/share/apex/stack/compose.humble.yaml",
      "active_enter_timestamp": "Mon 2026-06-15 20:00:00 CST",
      "inactive_enter_timestamp": "",
      "state_change_timestamp": "Mon 2026-06-15 20:00:00 CST",
      "healthy": true,
      "error": false
    }
  }
}
```

`teleop` 重启前同样执行 Robot Control 容器状态校验。

### GET /api/v1/modules/{module_id}/logs?lines=200

获取模块日志。
成功日志包含容器 stdout 和 stderr；Docker 权限或 daemon 错误仍返回 HTTP 500。
对于尚未创建容器的既有 Compose 模块，返回成功和空 `logs` 数组；
日志读取不创建容器，也不改变模块 Start 的结果。

示例：

```bash
curl "http://localhost:8080/api/v1/modules/robot/logs?lines=100"
```

返回：

```json
{
  "ok": true,
  "data": {
    "module": "robot",
    "service": "apex-robot.service",
    "lines": 100,
    "logs": [
      "2026-06-15T20:00:00 smoke log line"
    ]
  }
}
```

`lines` 范围：`1..2000`。

### GET /api/v1/modules/{module_id}/health

独立查询模块健康，不把进程运行状态当作健康。无 health 配置时返回
`state=unknown,healthy=null`；命令返回码为 0 时为 `healthy`，非零时为
`unhealthy`。`process_state` 同时给出当前归一化生命周期状态。

```bash
curl http://localhost:8080/api/v1/modules/camera/health
```

```json
{
  "ok": true,
  "data": {
    "module": "camera",
    "process_state": "running",
    "state": "healthy",
    "healthy": true,
    "returncode": 0,
    "output": "camera ready"
  }
}
```

## 系统状态接口

### GET /api/v1/system/health

系统健康状态。返回模块状态和 ROS Control 状态。只要存在容器错误或 Control
Error，`healthy=false`。

返回：

```json
{
  "ok": true,
  "data": {
    "healthy": true,
    "modules": [
      {
        "id": "robot",
        "name": "Robot Control",
        "description": "Marvin ROS control and robot state publisher.",
        "service": "apex-robot.service",
        "load_state": "loaded",
        "unit_file_state": "compose",
        "active_state": "active",
        "sub_state": "running",
        "result": "success",
        "exec_main_pid": 1234,
        "exec_main_status": 0,
        "fragment_path": "/usr/local/share/apex/stack/compose.humble.yaml",
        "active_enter_timestamp": "Mon 2026-06-15 20:00:00 CST",
        "inactive_enter_timestamp": "",
        "state_change_timestamp": "Mon 2026-06-15 20:00:00 CST",
        "healthy": true,
        "error": false
      }
    ],
    "control": {
      "control_ready": true,
      "control_error": false,
      "control_error_message": "",
      "arm_state": [0, 0],
      "arm_state_age_sec": 0.1,
      "current_mode": 0,
      "speed_factor": 1.0
    }
  }
}
```

### GET /api/v1/system/services

服务运行状态。等价于 `GET /api/v1/modules`。

返回：

```json
{
  "ok": true,
  "data": [
    {
      "id": "camera",
      "name": "Camera",
      "description": "GMSL quad camera and WebRTC stream.",
      "service": "apex-camera.service",
      "load_state": "loaded",
      "unit_file_state": "compose",
      "active_state": "active",
      "sub_state": "running",
      "result": "success",
      "exec_main_pid": 1234,
      "exec_main_status": 0,
      "fragment_path": "/opt/kernelmind/apex_camera/compose/camera-compose.yaml",
      "active_enter_timestamp": "Mon 2026-06-15 20:00:00 CST",
      "inactive_enter_timestamp": "",
      "state_change_timestamp": "Mon 2026-06-15 20:00:00 CST",
      "healthy": true,
      "error": false,
      "runtime": "docker-compose",
      "runtime_service": "camera",
      "container_name": "camera",
      "container_health": "healthy"
    }
  ]
}
```

### GET /api/v1/system/permissions

Compose 部署由 systemd 单独拥有启动周期；Backend 的 Docker restart policy 为
`no`。`apex-stack` 等待 `apex-container-control` 在成功 bind、chmod、chown 并确认
Unix socket 后发送 `READY=1`，再启动 Backend。控制服务重启时保留 socket 父目录，
容器挂载父目录而非单个 socket。新请求重新连接当前 socket；进行中的连接可中断，
不自动重放操作。控制服务 `READY` 不等于 HTTP 或 ROS 健康就绪。详见上述增量文档。

受限容器控制代理状态。前端启动模块前可调用该接口判断 Backend 是否可通过
Unix socket 管理固定 `apex` project 的白名单服务。Backend 不挂载 Docker socket，
前端也不得直接执行 `docker compose` 或安装脚本。

返回：

```json
{
  "ok": true,
  "data": {
    "user": "marvin",
    "euid": 1000,
    "root": false,
    "ready": true,
    "checks": [
      {
        "label": "docker compose start robot",
        "command": [
          "apexctl",
          "start",
          "robot"
        ],
        "allowed": true,
        "returncode": 0,
        "error": ""
      }
    ],
    "message": "Apex backend host control permissions are ready."
  }
}
```

若 `ready=false`，前端应提示运维人员在终端检查：

```bash
sudo systemctl status apex-container-control.service apex-stack.service
sudo apexctl status backend
```

### GET /api/v1/system/errors?lines=100

Compose 运行时读取 Backend 容器日志，并同时返回 `permissions`；该字段继续兼容前端通过系统错误接口判断受限控制 socket 是否就绪。native 开发模式下仍读取宿主 `journalctl`。

返回：

```json
{
  "ok": true,
  "data": {
    "lines": 100,
    "errors": [],
    "permissions": {
      "user": "marvin",
      "euid": 1000,
      "root": false,
      "ready": true,
      "checks": [
        {
          "label": "docker compose start robot",
          "command": [
            "apexctl",
            "start",
            "robot"
          ],
          "allowed": true,
          "returncode": 0,
          "error": ""
        }
      ],
      "message": "Apex backend host control permissions are ready."
    }
  }
}
```

`lines` 范围：`1..1000`。

## 机器人控制接口

### GET /api/v1/robot/status

返回 ROS Control 状态。

```json
{
  "ok": true,
  "data": {
    "control_ready": true,
    "control_error": false,
    "control_error_message": "",
    "arm_state": [0, 0],
    "arm_state_age_sec": 0.1,
    "current_mode": 0,
    "speed_factor": 1.0,
    "current_input_mode": 1,
    "current_input_mode_name": "teleop",
    "current_ik_input_source": 1,
    "current_ik_input_source_name": "vr",
    "go_home_status": {
      "state": "succeeded",
      "active": false,
      "completed": true,
      "success": true,
      "progress": 1.0,
      "max_joint_error_rad": 0.008,
      "feedback_fresh": true,
      "received": true,
      "age_sec": 0.1
    }
  }
}
```

总状态同时返回 `reset_status`。它与 `go_home_status` 使用相同字段和底层状态源：
Gento 客户端使用 `go_home_status`，Pro 客户端使用 `reset_status`。

Pro 平台的两个输入状态分别来自 transient-local 反馈 topic：

- `/tj/control/input_mode`：最终关节指令 mux；
- `/tj/info/ik_request_mux/active_source`：Teleop/QP 内部的 IK 请求源。

`current_input_mode`：`0=idle`、`1=teleop`、`2=planner`、`3=user`、
`4=replay`。`current_ik_input_source`：`0=idle`、`1=vr`、`2=vla`、
`3=replay`。
节点尚未发布状态时数值为 `-1`、名称为 `unknown`。

### POST /api/v1/robot/mode

Body：

```json
{
  "mode": 1
}
```

成功返回：

```json
{
  "ok": true,
  "data": {
    "success": true,
    "mode": 1,
    "error_code": 0
  }
}
```

兼容说明：`marvin_msgs/srv/Int` 同时包含 `success` 和 `error_code`。后端将 `success=true` 或 `error_code=0` 都视为成功，用于兼容底层 service 已执行成功但未正确置 `success=true` 的实现。

ROS service 返回失败时：

```json
{
  "ok": true,
  "data": {
    "success": false,
    "error": "Service returned error_code=1",
    "error_code": 1,
    "message": ""
  }
}
```

ROS service 不可用或超时时返回 `503`：

```json
{
  "detail": "Service unavailable: /tj/control/set_mode"
}
```

### 底盘遥操作模式

前端用三个按钮切换底盘是否参与遥操作：

| mode | 产品含义 | mode_name |
|---:|---|---|
| `0` | 无底盘 | `no_base` |
| `1` | 摇杆模式 | `joystick` |
| `2` | 全身模式 | `whole_body` |

设置模式：

```http
POST /api/v1/control/base_mode
Content-Type: application/json

{"mode": 2}
```

成功返回：

```json
{
  "ok": true,
  "data": {
    "success": true,
    "mode": 2,
    "mode_name": "whole_body"
  }
}
```

读取当前模式：

```http
GET /api/v1/control/base_mode
```

当前模式也包含在机器人状态和 `/ws/v1/events` 的 `control.base_mode`、
`control.base_mode_name` 字段中。后端将设置请求转发到 ROS service
`/control/base_teleop/set_mode`，并从 `/info/base_teleop/active_mode`
回读实际生效模式。

### POST /api/v1/robot/ready

调用 `/tj/control/set_ready`。

成功返回：

```json
{
  "ok": true,
  "data": {
    "success": true,
    "message": "ready"
  }
}
```

### POST /api/v1/robot/speed

Body：

```json
{
  "speed_factor": 1.0
}
```

成功返回：

```json
{
  "ok": true,
  "data": {
    "success": true,
    "speed_factor": 1.0,
    "error_code": 0
  }
}
```

参数小于 `0` 时：

```json
{
  "ok": true,
  "data": {
    "success": false,
    "error": "speed_factor must be greater than or equal to 0"
  }
}
```

### POST /api/v1/control/set_input（仅 Pro）

选择最终关节指令输入，后端调用 `/tj/control/set_input`：

```http
POST /api/v1/control/set_input
Content-Type: application/json

{"input":1}
```

`input` 定义：

- `0`：idle，不转发关节指令；
- `1`：teleop，转发 QP 控制器输出；
- `2`：planner；
- `3`：user，转发 VLA Host 的 `control/user/joint_cmd_A/B`；
- `4`：replay。

成功返回：

```json
{
  "ok": true,
  "data": {
    "success": true,
    "input": 1,
    "error_code": 0
  }
}
```

实际生效状态以 `/tj/control/input_mode` 为准，并通过
`GET /api/v1/robot/status` 的 `current_input_mode` 和
`current_input_mode_name` 返回。

### POST /api/v1/control/set_ik_input（仅 Pro）

选择 Teleop/QP 的 IK 请求源，后端调用 `/tj/control/set_ik_input`：

```http
POST /api/v1/control/set_ik_input
Content-Type: application/json

{"input":2}
```

`input` 定义：`0=idle`、`1=vr`、`2=vla`、`3=replay`。成功返回：

```json
{
  "ok": true,
  "data": {
    "success": true,
    "input": 2,
    "source": "vla",
    "error_code": 0
  }
}
```

非法值返回 `400`。实际生效状态以
`/tj/info/ik_request_mux/active_source` 为准，并通过
`GET /api/v1/robot/status` 的 `current_ik_input_source` 和
`current_ik_input_source_name` 返回。

上位机切换建议：

- VR EEF：先 `set_ik_input=1`，再 `set_input=1`；
- VLA EEF：先 `set_ik_input=2`，再 `set_input=1`；
- IKRequest 回放：先 `set_ik_input=3`，再 `set_input=1`（正常由 playback node 自动完成并在结束后恢复）；
- VLA 关节角：先 `set_input=3`，再 `set_ik_input=0`；
- 进入 planner、旧 bag 关节回放或 idle：先切 `set_input`，再将 `set_ik_input=0`。

这个顺序可避免从 VLA 关节模式切回 QP 时短暂转发旧的 IK 输出。切换 IK
来源时，IK mux 本身还会先发布一次双手 `available=false`，清除旧目标。

### POST /api/v1/robot/reset

调用 `/tj/control/go_home`。

成功返回：

```json
{
  "ok": true,
  "data": {
    "success": true,
    "message": "reset"
  }
}
```

### POST /api/v1/robot/go_home

调用 `/tj/control/go_home`。成功响应只表示回 Home 轨迹已经启动，不表示机器人
已经到达 Home：

```json
{
  "ok": true,
  "data": {
    "success": true,
    "message": "Homing started."
  }
}
```

### GET /api/v1/robot/go_home/status

返回 `/tj/info/go_home_status` 的最新 latched 状态：

```json
{
  "ok": true,
  "data": {
    "state": "running",
    "active": true,
    "completed": false,
    "success": false,
    "motion_id": 3,
    "progress": 0.72,
    "elapsed_sec": 2.4,
    "planned_duration_sec": 3.33,
    "max_joint_error_rad": 0.18,
    "position_tolerance_rad": 0.02,
    "stable_duration_sec": 0.2,
    "feedback_fresh": true,
    "feedback_age_sec": 0.002,
    "message": "Homing trajectory is running.",
    "received": true,
    "age_sec": 0.03
  }
}
```

`state` 取值：

- `unknown`：Backend 尚未收到 planner 状态；
- `idle`：planner 启动后尚未执行回 Home；
- `running`：轨迹正在执行或等待反馈稳定；
- `succeeded`：实际关节反馈进入误差阈值并持续达到稳定时间；
- `timeout`：轨迹结束后未能及时收敛，或关节反馈超时；
- `failed`：因缺少关节反馈等原因无法启动；
- `canceled`：被新的 `go_home` 或 `movej` 请求覆盖。

默认完成判据：最大关节误差不超过 `0.02 rad`，连续稳定 `0.2 s`；轨迹结束
后额外等待最多 `5 s`，关节反馈超过 `0.5 s` 未更新视为不新鲜。上述参数可在
`marvin_teleop/config/robot_param_*.yaml` 调整。

### GET /api/v1/robot/reset/status

Pro 平台使用 `POST /api/v1/robot/reset` 发起回 Home。该接口返回对应操作的
最新完成状态，字段、状态值和完成判据与上面的
`GET /api/v1/robot/go_home/status` 相同：

```json
{
  "ok": true,
  "data": {
    "state": "succeeded",
    "active": false,
    "completed": true,
    "success": true,
    "motion_id": 3,
    "progress": 1.0,
    "max_joint_error_rad": 0.008,
    "feedback_fresh": true,
    "message": "Home target reached and joint feedback is stable.",
    "received": true,
    "age_sec": 0.03
  }
}
```

平台对应关系：Gento 使用 `robot/go_home` 和 `robot/go_home/status`；Pro 使用
`robot/reset` 和 `robot/reset/status`。两者底层目前均调用 ROS
`control/go_home`，状态来源均为 `info/go_home_status`。

### POST /api/v1/gripper/restart

调用 `/control/reset_grippers`。

成功返回：

```json
{
  "ok": true,
  "data": {
    "success": true,
    "message": "grippers restarted"
  }
}
```

## 录制接口

录制由 `data_bag_recorder` ROS 节点负责；后端通过 `recorder/control`（`marvin_msgs/srv/JsonCommand`）转发控制命令，`data_bag_recorder` 不再启动独立 HTTP 服务器。录制接口仅在 `APEX_ROBOT_PLATFORM=pro` 时注册（gento 没有 `recorder/control` 服务）。

`recorder/control` 服务不可用或超时时返回 `503`：

```json
{
  "detail": "Service unavailable: recorder/control"
}
```

录制启动必须同时打开数据 MCAP 和 Camera 视频 MCAP。Camera 启动拒绝、服务不可用或
10 秒内无响应时，Core 关闭已打开的数据 writer，保持 `is_recording=false`，并通过
`503` 返回 Camera 的失败原因；失败目录保留供诊断。后端等待 recorder/control 最多
15 秒。超时的 Camera 请求可能仍在远端完成，Core 会尽力发送停止请求；此时应检查
Camera 日志和录制状态，不应把该次启动视为成功。

录制节点所在的 Teleop 容器继承 Host `apex-recording` 组 GID。配置好的
`BAG_STORAGE_ROOT/recorded_bags` 使用该组、setgid 和默认 ACL；新建 session 与
`video` 目录为 `2770`。该组成员资格使容器内的录制节点在设置目录权限时保留
setgid 位；录制根目录的默认 ACL 关闭 `other` 权限，使自动创建的 `data` 和
`record_<timestamp>` 目录也继承 `2770`。Camera 仍以 `apex-camera` 身份写入视频。
接口格式不变。

### POST /api/v1/record/start

开始录制。请求体可为空（录制全部白名单话题），或指定话题白名单：

```json
{
  "topics": ["/tj/joint_states", "/tj/info/arm_state"]
}
```

`topics` 会与录制节点的 `ALLOWED_TOPICS` 白名单取交集，非白名单话题被忽略。

返回：

```json
{
  "ok": true,
  "data": {
    "status": "started"
  }
}
```

Camera 启动失败示例：HTTP `503`，`{"detail":"Video recorder rejected start: create output directory: errno=13 (Permission denied): ..."}`。

已在录制中时返回 `data.status` 为 `already recording or no node`。

### POST /api/v1/record/stop

停止录制。

返回：

```json
{
  "ok": true,
  "data": {
    "status": "stopped"
  }
}
```

未在录制时返回 `data.status` 为 `not recording or no node`。

### GET /api/v1/record/status

查询录制状态。

返回：

```json
{
  "ok": true,
  "data": {
    "is_recording": false,
    "topics": [],
    "subscribed_topics": ["/tj/joint_states", "/tj/info/arm_state"]
  }
}
```

`topics` 为本次录制选择的话题（未指定时为空），`subscribed_topics` 为录制节点当前常驻订阅的白名单话题。

### GET /api/v1/record/topics

查询可录制话题（当前 ROS 图中命中白名单的话题及其类型）。

返回：

```json
{
  "ok": true,
  "data": {
    "topics": [
      {
        "name": "/tj/joint_states",
        "type": "sensor_msgs/msg/JointState"
      }
    ]
  }
}
```

### GET /api/v1/storage/status

查询存储状态。

返回：

```json
{
  "ok": true,
  "data": {
    "has_error": false,
    "error_message": null
  }
}
```

存储盘缺失等错误发生时 `has_error=true`，`error_message` 为提示信息（例如 `Storage disk not found, please insert and retry`）。

### POST /api/v1/storage/clear_error

清除存储错误状态。

返回：

```json
{
  "ok": true,
  "data": {
    "status": "cleared"
  }
}
```

## 兼容旧前端接口

旧接口不包裹 `ok/data`，保留用于兼容现有前端。

### POST /set_mode

Body：

```json
{
  "mode": 1
}
```

返回：

```json
{
  "status": "success",
  "result": {
    "success": true,
    "mode": 1
  }
}
```

### GET /get_current_mode

返回：

```json
{
  "status": "success",
  "mode": 0
}
```

### GET /get_robot_status

返回：

```json
{
  "status": "success",
  "robot_started": true,
  "robot_error": false,
  "last_error_time": null,
  "error_message": ""
}
```

`robot_started` 对应 `control_ready`。调用 `/set_ready` 或 `/api/v1/robot/ready` 成功后会返回 `true`。

### POST /set_ready

返回：

```json
{
  "status": "success",
  "result": {
    "success": true,
    "message": "ready"
  }
}
```

### POST /set_vel_ratio

Body：

```json
{
  "speed_factor": 1.0
}
```

返回：

```json
{
  "status": "success",
  "result": {
    "success": true,
    "speed_factor": 1.0
  }
}
```

### GET /get_speed_factor

返回：

```json
{
  "status": "success",
  "speed_factor": 1.0
}
```

### POST /api/robot/reset

返回：

```json
{
  "status": "success",
  "result": {
    "success": true,
    "message": "reset"
  }
}
```

### POST /api/gripper/restart

返回：

```json
{
  "status": "success",
  "result": {
    "success": true,
    "message": "grippers restarted"
  }
}
```

旧接口异常时统一返回：

```json
{
  "status": "error",
  "message": "error message"
}
```

## WebSocket 接口

所有 WebSocket 都由 Compose `backend` 容器提供，监听 `8080`。旧前端使用的 ROS topic bridge 已合并进后端，不再启动 `9090`。

### WS /ws/v1/modules

模块状态实时推送。每秒推送一次。

消息：

```json
{
  "type": "module_status",
  "data": [
    {
      "id": "robot",
      "name": "Robot Control",
      "description": "Marvin ROS control and robot state publisher.",
      "service": "apex-robot.service",
      "load_state": "loaded",
      "unit_file_state": "compose",
      "active_state": "active",
      "sub_state": "running",
      "result": "success",
      "exec_main_pid": 1234,
      "exec_main_status": 0,
      "fragment_path": "/usr/local/share/apex/stack/compose.humble.yaml",
      "active_enter_timestamp": "Mon 2026-06-15 20:00:00 CST",
      "inactive_enter_timestamp": "",
      "state_change_timestamp": "Mon 2026-06-15 20:00:00 CST",
      "healthy": true,
      "error": false
    }
  ]
}
```

### WS /ws/v1/logs/{module_id}

模块日志实时推送。
真实 stdout/stderr 均使用原 `type=log` 帧；同 ID 容器重启后继续跟随。
客户端断开释放订阅与日志进程；真实日志命令失败发送原 `type=error` 帧并关闭 1011。
HTTP 101 表示连接已建立；暂时没有日志时，原上位机仍可能显示 Connecting/WAITING。此文案行为不决定模块 Start 的结果。
对于尚未创建容器的既有 Compose 模块，连接保持打开且暂时不推送日志；
容器创建后自动附加日志，容器重建后附加新容器。此日志流不决定
`POST /api/v1/modules/{module_id}/start` 的成功或失败。

示例：

```text
ws://localhost:8080/ws/v1/logs/robot
```

消息：

```json
{
  "type": "log",
  "module": "robot",
  "service": "apex-robot.service",
  "line": "2026-06-15T20:00:00 smoke websocket log"
}
```

未知模块时：

```json
{
  "type": "error",
  "message": "\"Unknown module 'xxx'\""
}
```

随后服务端关闭连接，close code 为 `1008`。

### WS /ws/v1/events

模块状态或 Control 状态变化时推送。

消息：

```json
{
  "type": "system_event",
  "data": {
    "modules": [
      {
        "id": "robot",
        "name": "Robot Control",
        "description": "Marvin ROS control and robot state publisher.",
        "service": "apex-robot.service",
        "load_state": "loaded",
        "unit_file_state": "compose",
        "active_state": "active",
        "sub_state": "running",
        "result": "success",
        "exec_main_pid": 1234,
        "exec_main_status": 0,
        "fragment_path": "/usr/local/share/apex/stack/compose.humble.yaml",
        "active_enter_timestamp": "Mon 2026-06-15 20:00:00 CST",
        "inactive_enter_timestamp": "",
        "state_change_timestamp": "Mon 2026-06-15 20:00:00 CST",
        "healthy": true,
        "error": false
      }
    ],
    "control": {
      "control_ready": true,
      "control_error": false,
      "control_error_message": "",
      "arm_state": [0, 0],
      "arm_state_age_sec": 0.1,
      "current_mode": 0,
      "speed_factor": 1.0
    }
  }
}
```

### WS /ws/v1/topics

ROS topic 推送，替代旧 `marvin_websocket_server_py` 的 `9090` WebSocket。

连接地址：

```text
ws://localhost:8080/ws/v1/topics
```

连接建立后先推送 robot info：

```json
{
  "type": "robot_info",
  "topic": "/info/robot_info",
  "stamp_ns": null,
  "robot_type": "unknown",
  "controller_version": null,
  "controller_version_text": "",
  "base_model": null,
  "arm_model": null,
  "stand_shoulder_width_m": null,
  "stand_height_m": null,
  "stand_options": ["legacy", "new", "m6stand", "m6litestand", "user"]
}
```

`user` 支架的肩宽和高度在 deb 安装配置阶段由客户输入，并保存到
`/etc/apex/apex.env`。前端不负责录入或修改，只需直接使用后端返回的
`stand_shoulder_width_m` 和 `stand_height_m`；两项单位均为 m。

随后推送白名单 ROS topic。默认白名单：

- `/info/robot_state`
- `/info/arm_state`
- `/info/vr_connected`
- `/joint_states`

topic 消息：

```json
{
  "topic": "/info/robot_state",
  "type": "std_msgs/msg/Int16MultiArray",
  "stamp_ns": 123456789,
  "msg": {
    "data": [0, 0]
  }
}
```

### WS /ws/v1/teleop/control

Teleop 控制输入通道，独立于 `/ws/v1/topics`。用于前端向后端发送实时控制状态，后端转发到 ROS topic。

连接地址：

```text
ws://localhost:8080/ws/v1/teleop/control
```

footkey 消息：

```json
{
  "type": "footkey",
  "pressed": true
}
```

`pressed` 必须是 JSON boolean，不能传字符串。

遥操作动作范围切换：

```json
{
  "type": "teleop_motion_mode",
  "mode": "arms_head"
}
```

`mode` 支持：

- `full_body`：身体、头和双臂运动；
- `arms_only`：只允许双臂运动，锁定身体和头；
- `arms_head`：允许双臂和头运动，锁定身体。

成功返回当前模式及其数值：

```json
{
  "type": "teleop_motion_mode",
  "success": true,
  "mode": "arms_head",
  "value": 2
}
```

同一功能也提供 REST 接口：

```http
POST /api/v1/control/teleop_motion_mode
Content-Type: application/json

{"mode":"arms_head"}
```

后端调用 ROS service `/tj/control/set_teleop_motion_mode`。当前状态通过
`/tj/info/teleop_motion_mode` 回读，并出现在 `/ws/v1/events` 的
`control.teleop_motion_mode` 和 `control.teleop_motion_mode_name` 字段中。

只有左右手柄的使能键都松开时才允许改变模式。任一使能键按下时，ROS
service 会拒绝切换并保持当前模式；REST 接口返回失败，WebSocket 返回
`type=error`。请求不会排队，前端应保持原来的选中项，等用户松开使能后再发起切换。
重复设置当前模式属于幂等操作，不受此限制。

Teleop 的 IK 输入源也可通过同一个 WebSocket 切换：

```json
{
  "type": "ik_input",
  "input": 2
}
```

成功返回：

```json
{
  "type": "ik_input",
  "success": true,
  "input": 2,
  "source": "vla",
  "error_code": 0
}
```

`input` 定义与 `POST /api/v1/control/set_ik_input` 相同。ROS service 不可用、
超时或参数非法时返回 `type=error`；当前生效值仍应从 `/ws/v1/events` 的
`control.current_ik_input_source` 与 `control.current_ik_input_source_name` 读取。

后端转发：

- ROS topic：`/control/footkey`
- ROS type：`std_msgs/msg/Bool`
- `pressed=true` 发布 `Bool(data=true)`
- `pressed=false` 发布 `Bool(data=false)`
- WebSocket 断开或异常退出时，后端会自动发布 `Bool(data=false)`

成功处理后返回 ack：

```json
{
  "type": "footkey",
  "pressed": true
}
```

未知消息返回：

```json
{
  "type": "error",
  "message": "Unsupported teleop control message"
}
```

字段类型错误返回：

```json
{
  "type": "error",
  "message": "footkey.pressed must be boolean"
}
```

## Docker Compose 部署

DEB 的 `postinst` 先用安装器收集/保留逻辑部署值，再离线加载 dependency-only
Runtime Image，验证外置 release 和 18080 Backend smoke，最后切换唯一的
`apex-stack.service`。生产模块不再作为宿主 ROS systemd 服务运行。

安装器在交互式终端下提示输入；未通过命令行参数传入的字段使用数字菜单选择：

- `APEX_ROBOT_PLATFORM`：`1) gento` `2) pro`
- `APEX_COMPUTE_PLATFORM`：由安装包目标固定；Humble 包为 `orin`，Jazzy 包为
  `thor`，安装时不再向客户提供跨平台选择
- `APEX_ROBOT_MODEL`
  - Gento (`gento`)：`1) Gento_luna_v2` `2) Gento_skye_v1`
  - pro 平台：分两步选择后拼接为 `pro_arm_base` 格式（例如 `pro_m6s_696_new`）
    - `APEX_BASE_MODEL`：`1) new` `2) legacy`
    - `APEX_ARM_MODEL`：`1) m6s_696` `2) m3s_615` `3) m6s_lite_615` `4) m6s_lite_680` `5) m6s_lite_750` `6) m6s_809`
- `APEX_WRIST_CAMERA`：`1) d405ga` `2) shw5g`，默认 `d405ga`
- `APEX_ROBOT_IP`：机械臂控制器 IPv4 地址；首次生成 `tj_config` 时导入当前
  active profile，之后由 `profiles.<platform>.<arm>.robot_control.robot_ip` 管理
- Camera source/flip 不修改 release 内的只读 `quad_quickview.yaml`，而是按
  `robot_platform`、`compute_platform`、`wrist_camera` 和 `camera.slots` 渲染
  `/config/generated/current/camera.yaml`
- `APEX_TOOL_TYPE`：`1) dm` `2) zy` `3) wuji` `4) none`
- `APEX_TELEOP_MODE`：`1) controller` `2) dexhand`
- `APEX_ROS_NAMESPACE`：Gento 和 Pro 核心 ROS 图命名空间，默认 `tj`
- `ROS_DOMAIN_ID`
- `ROS_LOCALHOST_ONLY`
- DNSMasq DHCP 配置

非交互模式（例如 `--robot-platform`/`--robot-model`/`--wrist-camera`/`--robot-ip`/`--tool-type`/`--teleop-mode` 命令行参数，或对应的 `APEX_*` 环境变量）仍然接受原始字符串，但 `--robot-platform` 只支持 `gento|pro`，`--wrist-camera` 只支持 `d405ga|shw5g`。打包流程内部仍传递 `--compute-platform`，其值必须与 DEB 的 ROS 目标矩阵一致，不能作为客户安装选项。

开机只自动拉起 Backend，以及配置启用时的 DNSMasq；其余模块由 API 按需启动：

```bash
sudo systemctl status apex-stack.service
sudo apexctl status backend
sudo apexctl status robot
sudo apexctl start camera
sudo apexctl logs camera 200
```

`apexctl` 每次操作都重新读取 root-owned `apex.env` 和当前 `tj_config/runtime.env`，
再以固定 Compose 文件强制重建目标容器。因此 `storage.bag_storage_root`、DDS、Robot
IP、Camera source/flip 等 apply 后不受旧容器静态启动参数影响。root 侧只把配置文件
当作数据解析，不执行其中的 shell 内容。

Backend 不挂载 `/var/run/docker.sock`。它只挂载 root-owned Unix socket；控制代理
固定 project、Compose 文件、六个 service、动作与日志行数，不能控制其他容器。
Camera 的 Argus 故障恢复复用该 socket，但宿主动作只白名单允许
`systemctl restart nvargus-daemon.service`，不接受任意 systemd unit 或参数。
宿主只保留 `apex-stack.service` 和 `apex-container-control.service` 两个生产 unit。

## Terminal ROS CLI

Compose 服务和 terminal 必须使用同一套 ROS domain/DDS 逻辑配置。若宿主已选装
匹配的 ROS，安装脚本提供 `/etc/apex/apex_ros_env.sh`，手动调用 ROS service 前执行：

```bash
source /etc/apex/apex_ros_env.sh
ros2 daemon stop
ros2 service list -t
ros2 service call /tj/control/set_mode marvin_msgs/srv/Int "{data: 0}"
```

全新 Docker-only 设备不保证宿主存在 `ros2` CLI；这不影响容器内模块运行。宿主未
安装匹配 ROS 时，该脚本只导出逻辑配置并给出提示，不尝试 source 不存在的路径。

## 冒烟测试

测试代码位于 `Apex_Deploy/UI_node/apex_backend/test/test_api_smoke.py`，覆盖：

- `backend_connect` 握手：机器人配置读取（config 优先于 `/tj/info/robot_info`）
- 模块管理 REST：列表、状态、启动、停止、重启、日志
- API 返回的兼容 `service` 字段不变，并包含 `runtime=docker-compose`
- DNSMasq 模块：`dnsmasq` 状态、启动、停止
- Teleop 容器启动守卫拒绝
- 系统 REST：健康、服务、权限、错误
- 机器人 REST：状态、模式、Ready 服务调用、速度、复位、夹爪重启
- 旧前端兼容接口
- OpenAPI JSON
- WebSocket：模块状态、日志、系统事件、ROS topic 推送

运行：

```bash
cd /path/to/test_apex_ws/src/Apex_Deploy
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=UI_node/apex_backend \
  python3 -m pytest -q UI_node/apex_backend/test/test_api_smoke.py
```

### Tool 2.0.0 staging package integration (2026-10-12)

The corrected Tool package supplies tool.yaml pointing to apex-tool-overlay.service.
Existing module routes use the documented generic systemd normalization; Tool
execution remains inside Common Humble Runtime 1.0.3 (ABI humble-r2), independently
of host Python/ROS. Status describes the lifecycle facade; health without an adapter
remains unknown/null and does not prove actuator readiness. See
[Tool package integration API update](api_updates/API_UPDATE_20261012_tool_package_runtime.md).
Source implementation and non-formal package validation are separate from formal
release/product/hardware acceptance.


## Gento Runtime / 配置迁移兼容说明（2026-10-15）

- Gento 支持 Gento_luna_v2、Gento_luna_v3_615、Gento_luna_v3_680、Gento_luna_v3_750、Gento_skye_v1、Gento_skye_v2_920；已有别名继续接受，统一配置导入时转为规范名称。
- 保留 `GET /api/v1/robot/faults`、`POST /api/v1/robot/clear_fault`，以及 set_mode 失败时的故障快照。
- 遥操运动范围保留 `3=arms_body`，包括现有 HTTP 与 WebSocket 请求语义。
- Gento Robot profile 可保存和渲染 IP、周期、PD、工具动力学、speed/accel；工厂关节拓扑不由配置表单覆盖。
- Gento Teleop/QP 继续使用各型号工厂配置。本轮未增加其可编辑参数域，也未将 Pro recording 路由开放给 Gento。
- Gento 录制/回放继续使用 `gento_replay` 的已有服务与独立 UI，录制根目录通过 `BAG_STORAGE_ROOT` 同步。

## Runtime startup prerequisite — Core1.1.7.2 / Common Runtime1.0.4

Public REST/WS request and response schemas remain unchanged. New deployments use
Core-owned SDK4.7.1 ABI4.7, mounted read-only from the selected Core release. The
SDK-free Runtime verifies ownership, private library checksum/version and compatible
Core metadata before starting the Backend or other Common service processes.
Missing/mismatched payload fails startup; no host-global or previous-release SDK
fallback is supported. Runtime ABI remains humble-r2 / module API1 for the frozen
Tool2.0.0 overlay; explicit SDK owner/payload fields distinguish deployment pairs.
Rollback must restore the previous Core release and its paired Runtime together.
See [the self-contained runtime API update](api_updates/API_UPDATE_20261017_core_owned_sdk_runtime.md).
