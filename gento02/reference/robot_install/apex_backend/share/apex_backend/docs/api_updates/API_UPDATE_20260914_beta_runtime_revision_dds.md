# API 更新：Beta Runtime Revision 与 DDS Apply 闭环

文档版本：1.0
发布日期：2026-09-14
API：`v1`
适用软件版本：Apex `1.0.8.55pro`
适用 API / Schema：HTTP/WS API `v1`，Config Schema `1`
基础文档：[Apex Unified Backend API v1](../API.md)

## 1. 更新摘要

本次不新增接口字段，修复配置保存、激活、Backend 重启与状态确认的运行闭环：

- Beta 与 Backend 统一使用 `/home/<RUN_USER>/.tj_config/apex-beta`；
- 新 Backend 进程加载 active `runtime.env` 中的 `APEX_CONFIG_REVISION`；
- DDS 变化会在响应发送后重建 Backend；
- ROS state 与 TopicBridge 初始化成功后才清除 `backend` pending；
- 前端不再因两套 state/revision 长期显示“配置待生效”。

## 2. 受影响接口

| 方法 | 路径 | 变化 |
|---|---|---|
| `PATCH` | `/api/v1/config` | 仍只生成 candidate，不立即改变运行进程 |
| `POST` | `/api/v1/config/apply` | 激活 revision；涉及 Backend 时在响应后安排重启 |
| `GET` | `/api/v1/config` | 新 Backend 就绪后 `applied_revision` 与 `pending_restart` 自动收敛 |
| `GET` | `/api/v1/config/apply-readiness` | 安全门禁结构不变 |
| `GET` | `/ws/v1/events`、`/ws/v1/topics` | DDS 重启期间会断开，进程恢复后可重连 |

统一成功信封和错误信封均不变。

## 3. DDS Apply 时序

```text
PATCH 保存 candidate
  -> POST apply 完成 423 安全检查
  -> generated/current 指向新 revision
  -> 返回 apply 响应
  -> 重建 Backend 容器/重启 native Backend
  -> 新进程读取 APEX_CONFIG_REVISION、DDS、Domain、Robot Model
  -> ROS state 初始化
  -> TopicBridge 初始化
  -> 整批 mark_applied(revision, pending_modules)
  -> pending_restart=[]，applied_revision=revision
```

若 ROS/DDS/TopicBridge 初始化失败，不会提前确认 revision，`backend` 继续保留在
`pending_restart`。系统恢复 applied runtime，并用旧 DDS 重建原先运行的模块；完整
pending 仍保留，便于修正 candidate 后重试。

## 4. 前端处理要求

当 apply 响应的 `data.result.scheduled_after_response` 包含 `backend` 时：

1. 展示“Backend 正在重启”；
2. WebSocket 断开视为预期状态，不弹永久故障；
3. 使用退避方式重连 `/ws/v1/events`、`/ws/v1/topics`、`/ws/v1/modules`；
4. 重连后重新请求 `GET /api/v1/config`；
5. 只有 `pending_restart=[]`、`applied_revision==revision` 且不存在
   `candidate_revision` 时清除“配置待生效”。

## 5. 兼容性与错误

- 请求/响应 JSON Schema 未变化；旧前端可继续调用。
- 401/503 仍仅在 token 模式下可达；默认局域网 `unsecured` 行为不变。
- 409 revision/写锁、413 请求体上限、423 实时安全门禁保持不变。
- DDS 重启期间短暂连接失败不属于 API 错误；超过现场约定的恢复超时后再显示故障。

## 6. 运维可观测性

正式 Compose 安装使用 `apex-stack.service` 与 `apexctl`；native recovery 模式使用
`apex-backend.service`。两种模式都必须从 active runtime 加载 revision 和 DDS，
不得手工同步 `/etc/apex/apex.env`。

## 7. 通用协议、认证与错误

- Base URL：`http://<robot-host>:8080`
- HTTP Content-Type：有请求体的接口使用 `application/json`；成功响应为 JSON。
- 认证：读取接口与 WebSocket 不需要 token。`PATCH /api/v1/config` 和
  `POST /api/v1/config/apply` 仅在 `security_mode=token` 时要求
  `X-Apex-Config-Token`；默认可信局域网模式为 unsecured。
- 通用成功结构：`{"ok":true,"data":{...}}`。
- 通用错误结构：`{"detail":{"code":"...","message":"..."}}`。

| HTTP | code | 含义 |
|---|---|---|
| 400 | `confirmation_required` / `invalid_request` | apply 未确认或请求内容非法 |
| 401 | `unauthorized` | token 模式下凭据缺失或错误 |
| 409 | `revision_conflict` / `config_operation_in_progress` | revision 冲突或已有写操作 |
| 423 | `robot_busy` | 实时安全门禁未通过 |
| 503 | `apply_failed` / `security_not_configured` | 模块恢复失败或 token 模式配置不完整 |

错误示例：

```json
{
  "detail": {
    "code": "revision_conflict",
    "message": "Requested revision is not current",
    "current_revision": 13
  }
}
```

## 8. 受影响 Endpoint 合同

### `PATCH /api/v1/config`

用途：保存 candidate revision，不立即重启。Path/query 参数：无。

```json
{
  "base_revision": 12,
  "schema_version": 1,
  "expected_robot_model": "pro_m6s_696_new",
  "patch": {"deployment": {"ros": {"dds": "cyclone"}}}
}
```

成功为 `200`：

```json
{
  "ok": true,
  "data": {
    "revision": 13,
    "changed_paths": ["deployment.ros.dds"],
    "affected_modules": ["robot", "teleop", "camera", "tool", "backend"],
    "pending_restart": ["robot", "teleop", "camera", "tool", "backend"]
  }
}
```

该调用同步完成，建议客户端超时 30 秒。

### `POST /api/v1/config/apply`

用途：激活当前 revision 并应用待重启模块。Path/query 参数：无。

```json
{"revision":13,"confirm":true}
```

成功为 `200`。涉及 Backend 时响应中的
`data.result.scheduled_after_response=["backend"]` 表示 HTTP 响应后异步重建；此时
`data.state.pending_modules` 在新 Backend 完成初始化前仍保留整批模块。同步模块最长
等待 360 秒；收到响应后按第 4 节重连，不应重复提交 apply。

### `GET /api/v1/config`

用途：读取 current/candidate、`revision`、`applied_revision` 与
`pending_restart`。无 Header、path/query 参数或请求体。成功为 `200`：

```json
{
  "ok": true,
  "data": {
    "revision": 13,
    "applied_revision": 12,
    "pending_restart": ["robot", "teleop", "camera", "tool", "backend"]
  }
}
```

该接口同步只读，建议超时 30 秒。

### `GET /api/v1/config/apply-readiness`

用途：读取待应用模块与实时安全门禁。无 Header、path/query 参数或请求体。成功为
`200`，返回 `data.revision`、`data.modules`、`data.ready` 与
`data.blockers`。该接口同步只读，建议超时 30 秒。

### WebSocket `/ws/v1/events`、`/ws/v1/topics`、`/ws/v1/modules`

用途：推送事件、ROS topic 与模块状态。无需请求体或 token；成功升级为 WebSocket。
Backend apply 会使连接暂时断开，客户端必须退避重连并重新 GET Config。当前不支持
跨进程连接保持，也不承诺固定断开时长。

## 9. 兼容与验证记录

- 已实现：统一 `apex-beta` 根目录、active runtime precedence、Backend 延迟确认、
  apply 失败恢复与 WebSocket 线程卸载。
- 不支持：在 Backend 重启期间保持原 WebSocket 会话。
- 验证：`test/test_api_smoke.py` 覆盖 lifespan 延迟确认与失败关闭；
  `test/test_unified_config.py` 覆盖 revision、pending 与恢复；
  `test/test_container_packaging.py` 覆盖 active runtime 加载合同。
