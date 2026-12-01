# API 更新：停止容器的模块健康状态语义

- 文档版本：1.0
- 日期：2026-09-20
- 适用软件版本：Apex `1.0.8.55pro`
- API 版本：`v1`
- Schema 版本：不变
- 基础文档：[../API.md](../API.md)
- 实现状态：已实现并有自动化测试；本文不描述计划功能

## 1. 变更摘要

模块状态继续使用既有字段和响应层级，但停止容器不再暴露 Docker 保留的旧
`State.Health.Status`。`container_health` 只表示正在运行的容器的当前 healthcheck
结果。正常停止与异常退出由退出码区分。

本次是向后兼容的语义修正：没有增加、删除或重命名字段，没有改变模块 ID、HTTP
路径、鉴权方式或请求格式。

## 2. 兼容性与迁移

- 现有客户端可以继续读取 `healthy`、`error`、`sub_state` 和
  `container_health`。
- 客户端不得把停止容器遗留的 Docker health 值当作当前故障；新实现对停止容器
  固定返回 `container_health=null`。
- `healthy=false` 本身不代表错误；停止成功时同时返回 `error=false`。
- 不需要配置迁移、数据库迁移或 API 版本升级。

## 3. 通用协议

- 认证：沿用基础文档。模块读取与生命周期接口未新增认证要求。
- Content-Type：成功与错误响应均为 `application/json`。
- 合法模块 ID：`camera`、`dnsmasq`、`robot`、`teleop`、`tool`。
- 成功信封：`{"ok":true,"data":...}`。

### ModuleStatus 字段

| 字段 | 类型 | 语义 |
|---|---|---|
| `active_state` | string | 运行中为 `active`，停止为 `inactive` |
| `sub_state` | string | 运行中为 Docker status/health；停止后为 `exited` |
| `result` | string | 正常停止为 `success`，非零退出为 `exit-code` |
| `exec_main_status` | integer/null | Docker 退出码 |
| `healthy` | boolean | 仅运行且当前 health 非 `starting/unhealthy` 时为 `true` |
| `error` | boolean | 运行中 unhealthy 或停止时非零退出为 `true` |
| `container_health` | string/null | 仅运行中为 `healthy`、`starting`、`unhealthy` 或 `null` |

状态映射：

| Docker inspect | `active_state` | `sub_state` | `result` | `healthy` | `error` | `container_health` |
|---|---|---|---|---:|---:|---|
| running + healthy | active | healthy | success | true | false | healthy |
| running + starting | active | starting | success | false | false | starting |
| running + unhealthy | active | unhealthy | success | false | true | unhealthy |
| running without Health | active | running | success | true | false | null |
| exited, code 0 | inactive | exited | success | false | false | null |
| exited, nonzero | inactive | exited | exit-code | false | true | null |

## 4. GET `/api/v1/modules`

### Purpose

返回所有可管理模块的当前状态。

### Headers and parameters

- 请求 Header：无新增要求。
- Path/Query 参数：无。
- Request body：无。

### Success

- Status：`200 OK`
- Schema：`data` 是 `ModuleStatus[]`。

```json
{
  "ok": true,
  "data": [
    {
      "id": "robot",
      "active_state": "inactive",
      "sub_state": "exited",
      "result": "success",
      "exec_main_status": 0,
      "healthy": false,
      "error": false,
      "container_health": null
    }
  ]
}
```

## 5. GET `/api/v1/modules/{module_id}/status`

### Purpose

返回指定模块的当前状态；`robot` 仍附加既有 `control` 字段。

### Headers and parameters

- Path：`module_id`，必填，取值见第 3 节。
- Query：无。
- Request body：无。

### Success

- Status：`200 OK`
- Schema：`data` 为一个 `ModuleStatus`。

```json
{
  "ok": true,
  "data": {
    "id": "camera",
    "active_state": "inactive",
    "sub_state": "exited",
    "result": "exit-code",
    "exec_main_status": 3,
    "healthy": false,
    "error": true,
    "container_health": null
  }
}
```

## 6. POST lifecycle endpoints

### Methods and paths

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/v1/modules/{module_id}/start` | 启动模块并返回启动后的状态 |
| POST | `/api/v1/modules/{module_id}/stop` | 优雅停止模块并返回停止后的状态 |
| POST | `/api/v1/modules/{module_id}/restart` | 重建模块并返回重启后的状态 |

### Headers and parameters

- Header：沿用基础文档；无新增 Header。
- Path：`module_id`，必填，取值见第 3 节。
- Query：无。
- Request body：无。

### Success

- Status：`200 OK`
- Schema：`data.action`、`data.module`、`data.service`、
  `data.status: ModuleStatus`。

```json
{
  "ok": true,
  "data": {
    "action": "stop",
    "module": "robot",
    "service": "apex-robot.service",
    "status": {
      "id": "robot",
      "active_state": "inactive",
      "sub_state": "exited",
      "result": "success",
      "exec_main_status": 0,
      "healthy": false,
      "error": false,
      "container_health": null
    }
  }
}
```

## 7. WebSocket `/ws/v1/modules`

### Purpose and connection

连接后接收模块状态快照。无需发送请求消息，现有重连策略不变。

### Message schema

```json
{
  "type": "module_status",
  "data": [
    {
      "id": "robot",
      "active_state": "inactive",
      "sub_state": "exited",
      "result": "success",
      "healthy": false,
      "error": false,
      "container_health": null
    }
  ]
}
```

连接断开时客户端按既有策略重连；服务端状态轮询周期仍约 1 秒。

## 8. 错误响应

| Status | Condition | Example code/detail |
|---|---|---|
| 404 | 未知 `module_id` | `Unknown module 'x'` |
| 409 | Teleop 启动时 Robot 未就绪 | `Teleop start rejected` |
| 500 | Host control/Compose 操作失败 | 控制器返回的错误详情 |

```json
{
  "detail": "Host control socket unavailable (/run/apex-host-control/backend.sock)"
}
```

状态查询若控制面本身不可用，仍按基础合同返回
`sub_state=control-error,result=compose-status-failed,error=true`。

## 9. 同步、超时与重连

- HTTP lifecycle 调用是同步的：Compose 动作完成后再读取并返回状态。
- Robot stop 保留 60 秒优雅退出窗口，以便 rolling recorder 落盘；其他模块保留
  20 秒窗口。
- start/restart 仍等待真实 Docker health/running 状态，不会提前伪报 healthy。
- HTTP 客户端超时应覆盖相应 lifecycle 窗口；WebSocket 按第 7 节重连。

## 10. 验证说明

发布验证覆盖：停止 exit 0/非零且 Docker 保留 healthy/unhealthy 的组合、运行中
healthy/starting/unhealthy、无 Health block 的运行容器，以及 status 只读路径。
验收标准是停止容器始终 `container_health=null`，同时由退出码准确区分成功与错误。
