# API 更新：现场局域网配置安全 MVP

文档版本：1.0
发布日期：2026-09-10
API 基线：`v1`
兼容性：新增接口与错误码；已有配置字段和 Schema version 保持 `1`

## 1. 更新摘要

本次更新将统一配置能力收口为客户现场可试发布的局域网 MVP：

- 配置写接口强制设备 token，未正确配置时默认关闭写入；
- 安装阶段自动生成强 token，并限制 `/etc/apex/apex.env` 文件权限；
- 新增 apply-readiness，在 Robot、Teleop、Tool 重启前核验实际安全状态；
- apply 时再次核验，避免“检查后又运动”的状态被直接应用；
- 配置写操作串行化，并限制请求体大小；
- 配置 API 的请求模型错误统一为对象信封；
- Schema 增加稳定顺序、数组标签和完整默认值元数据。

适用边界：受信任、隔离的现场局域网。HTTP 中的设备 token 不能替代 TLS 和
用户身份，不允许直接暴露到互联网。

## 2. 新增接口

### GET `/api/v1/config/apply-readiness`

读取当前 revision 的 `pending_restart`，并判断是否允许执行 apply。无需 token，
无副作用。客户端不得缓存此结果；Backend 在 apply 时会再次检查。

成功响应：

```json
{
  "ok": true,
  "data": {
    "revision": 24,
    "modules": ["robot", "teleop"],
    "ready": false,
    "blockers": [
      {
        "code": "robot_moving",
        "message": "Robot joint velocity has not remained below the safety threshold"
      }
    ],
    "checked_modules": ["robot", "teleop"],
    "state": {
      "robot_service_active": true,
      "current_mode": 0,
      "current_input_mode": 0,
      "current_ik_input_source": 0,
      "joint_state_healthy": true,
      "max_joint_velocity_rad_s": 0.031,
      "max_safe_joint_velocity_rad_s": 0.02,
      "stationary_duration_sec": 0.0,
      "required_stationary_sec": 1.0,
      "motion_stationary": false
    }
  }
}
```

`ready=true` 的规则：

- 仅 Camera/Backend 等非运动模块待应用：直接允许；
- Robot/Teleop：Robot service 未运行，或控制状态健康且 mode、joint input、IK
  input 均为 0，Go Home/回放未运行，关节速度反馈新鲜，并连续满足静止阈值；
- Tool：Tool service 必须停止；若还同时影响 Robot/Teleop，也必须满足上述条件；
- 任一必需状态无法读取：默认拒绝。

可能的 `blockers[].code`：

| code | 含义 |
|---|---|
| `tool_service_active` | Tool 尚未停止 |
| `tool_state_unavailable` | Tool service 状态不可用 |
| `robot_service_state_unavailable` | Robot service 状态不可用 |
| `robot_service_error` | Robot service 报错 |
| `safety_state_unavailable` | ROS 安全状态节点不可用 |
| `control_state_stale` | Robot 控制状态缺失或过期 |
| `robot_mode_not_idle` | Robot mode 不是 0 |
| `joint_input_not_idle` | joint input 不是 0 |
| `ik_input_not_idle` | IK input 不是 0 |
| `go_home_active` | Go Home 正在运行 |
| `playback_active` | 回放正在运行 |
| `joint_state_stale` | 关节速度反馈缺失、非法或过期 |
| `robot_moving` | 关节速度未连续满足静止阈值 |

## 3. 写接口鉴权变更

当前现场默认 `unsecured`，以下接口不读取 token Header。仅当
`APEX_CONFIG_ALLOW_UNSECURED_WRITES=0` 显式切回 token 模式时，以下接口强制请求头：

```http
X-Apex-Config-Token: <43-128 位 base64url/hex token>
```

| 方法 | 路径 |
|---|---|
| `PATCH` | `/api/v1/config` |
| `POST` | `/api/v1/config/apply` |
| `POST` | `/api/v1/config/rollback` |

仅 token 模式下，缺少或 token 不一致：

```http
HTTP/1.1 401 Unauthorized
```

```json
{
  "detail": {
    "code": "unauthorized",
    "message": "Missing or invalid X-Apex-Config-Token"
  }
}
```

仅 token 模式下，设备未配置合规 token：

```http
HTTP/1.1 503 Service Unavailable
```

```json
{
  "detail": {
    "code": "security_not_configured",
    "message": "Configuration writes are disabled because APEX_CONFIG_API_TOKEN is missing or invalid"
  }
}
```

`GET /api/v1/config/schema` 的 `data.security_mode` 可能是：

- `token`：写接口可在携带正确 token 时使用；
- `writes-disabled`：token 模式下 token 缺失或非法，写接口全部关闭；
- `unsecured`：`APEX_CONFIG_ALLOW_UNSECURED_WRITES=1`，三个写接口跳过 token
  Header 校验。此模式不影响 423、409、413、revision 和失败恢复。

原先的 `compatibility-unsecured` 仍保持废弃，不复用该值。

## 4. apply 行为变更

`POST /api/v1/config/apply` 请求结构不变：

```json
{"revision": 24, "confirm": true}
```

如果安全检查失败：

```http
HTTP/1.1 423 Locked
```

```json
{
  "detail": {
    "code": "robot_busy",
    "message": "Robot is not in a verified safe state for configuration apply",
    "safety": {
      "ready": false,
      "blockers": [],
      "checked_modules": ["teleop"],
      "state": {}
    }
  }
}
```

此时不会调用 `activate_for_apply`，不会重启模块，revision 仍保持待应用状态。

## 5. 并发、大小与错误信封

- PATCH、apply、rollback 共用一个非阻塞写锁；另一个操作正在进行时返回
  `409 config_operation_in_progress`。当前生产部署为单 Uvicorn worker；未来若
  改为多 worker，必须将锁升级为跨进程锁。
- `/api/v1/config` 下 POST/PATCH/PUT 默认最多 262144 bytes。超过后返回
  `413 payload_too_large`，不进入路由、不产生 revision。
- 请求模型解析失败统一返回：

```json
{
  "detail": {
    "code": "invalid_request",
    "message": "Request validation failed",
    "errors": [
      {"path": "base_revision", "message": "Field required", "code": "missing"}
    ]
  }
}
```

- `detail.errors` 固定为数组；revision/model/schema 冲突的当前值统一放入
  `detail.context`，避免同一字段在数组与对象之间变形。

- 无变化 PATCH 仍返回成功，并明确包含
  `changed_paths:[]`、`affected_modules:[]`、`pending_restart`。
- PATCH 和 rollback 只渲染候选 revision，不再提前切换 `generated/current`；即使
  模块或 Backend 在用户确认前意外重启，也继续读取上一份已应用 revision。只有
  通过安全检查的 apply 才激活候选运行时。

## 6. Schema 元数据

Schema version 仍为 `1`，因为此次只补 UI 元数据，没有改变持久化字段含义：

- 每个对象提供 `x-order`；
- 固定数组提供 `x-item-labels`；
- 所有当前可配置叶子提供 `default`；
- Home、QP、WebRTC 等数值最大值与 Backend 实际校验一致；
- 腕部相机、工具类型、遥操模式提供 enum/enumNames。

页面当前值必须来自 GET Config；Schema `default` 仅用于显示出厂默认值及构造
`null` 恢复默认的确认信息。

## 7. 部署配置

| 环境变量 | 默认值 | 说明 |
|---|---:|---|
| `APEX_CONFIG_API_TOKEN` | 安装时随机生成 | 43–128 位 base64url/hex |
| `APEX_CONFIG_ALLOW_UNSECURED_WRITES` | `1` | 默认跳过 token 校验；设为 `0` 恢复 token 模式；改后重建 Backend |
| `APEX_CORS_ALLOWED_ORIGINS` | `*` | 当前局域网默认；也可设置逗号分隔前端 Origin 白名单 |
| `APEX_CONFIG_MAX_BODY_BYTES` | `262144` | 配置 HTTP Body 上限 |
| `APEX_CONFIG_JOINT_STATE_STALE_SEC` | `1.0` | 关节状态最大允许年龄，秒 |
| `APEX_CONFIG_MAX_SAFE_JOINT_VELOCITY_RAD_S` | `0.02` | 静止速度阈值，rad/s |
| `APEX_CONFIG_REQUIRED_STATIONARY_SEC` | `1.0` | 连续静止时间，秒 |

安装后 `/etc/apex/apex.env` 权限为 `root:<安装用户组> 0640`。安装脚本不会在
终端打印 token。前端设备通过现场配对或运维人员带外取得 token；禁止经 URL、
日志、localStorage、埋点或错误上报传递。

升级兼容：安装器仍保留或生成合规备用 token，但默认运行时不读取它。切回 token
模式前应完成前端 Header 支持与 token 配对；token 模式下显式传入非法 token 会使
安装失败，避免悄悄忽略人为配置。

## 8. 前端迁移要求

1. Schema 返回 `writes-disabled` 时禁用保存、应用、回滚。
2. `security_mode=token` 时所有写请求增加 token header，401/503 均不得无限自动
   重试；`security_mode=unsecured` 时不发送 token，也不得把它误判为写入关闭。
3. PATCH 后轮询 apply-readiness；显示 blockers，并在 `ready=true` 后才开放确认。
4. 即使 readiness 刚为 true，仍正确处理 apply 的 423，因为状态可能已改变。
5. 处理 409 `config_operation_in_progress`，短暂等待后由用户重试；不要自动覆盖。
6. 忽略未知 `x-*` 元数据，使用 `x-order` 和 `x-item-labels` 稳定渲染。

## 9. 回归与发布验收

代码级验证已覆盖：默认 unsecured 无 Header 写入、token fail-closed 回退、401、423、
安全静止 dwell、Schema 元数据、请求大小限制、CORS 解析、保存/应用事务和安装器
权限。隔离的真实 Uvicorn Unix socket 契约测试已验证两种鉴权模式下的 Schema、
统一错误、PATCH、readiness 和 apply。

客户现场放行前仍必须在目标 deb 与真实机械臂上完成：

- 安装/升级后鉴权开关、备用 token 与文件权限检查；
- Robot 运动中、控制源非 idle、反馈断开时 apply 均返回 423；
- Robot 静止且所有控制源 idle 后 apply 成功；
- Tool 运行时阻断、停止后应用成功；
- Robot/Teleop/Camera/Tool 各模块应用失败后的旧 revision 恢复；
- 生产 Docker Compose 模式，以及仅用于开发/迁移恢复的 native 兼容路径；
- 默认 `*` 或现场显式 Origin 白名单下的 CORS 预检，以及与所选 security_mode 一致的写请求。

完成上述真机验收前，状态应标记为“代码级 MVP 完成，现场候选版”，不能标记为
“无条件量产发布”。
