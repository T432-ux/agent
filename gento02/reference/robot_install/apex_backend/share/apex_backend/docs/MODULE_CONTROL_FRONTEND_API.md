# 模块启动与失败提示 API 对接说明

日期：2026-11-04。交接对象：前端开发同事。

目标：Robot、Camera、Tool、Teleop、dnsmasq 的启动、停止、重启操作失败时，页面显示原因；操作完成后继续显示实际运行状态，并能查看对应模块日志。

本文约定接口与交互，供前端同事在自己的代码分支实现。

## 1. 接口清单

REST 基址为 `http://<用户配置的主机IP>:8080/api/v1`，WebSocket 基址为 `ws://<主机IP>:8080`。沿用现有部署的访问方式，本文不新增认证流程。`module_id` 为 `robot`、`camera`、`tool`、`teleop` 或 `dnsmasq`。

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| POST | `/api/v1/modules/{module_id}/start` | 启动 |
| POST | `/api/v1/modules/{module_id}/stop` | 停止 |
| POST | `/api/v1/modules/{module_id}/restart` | 重启 |
| GET | `/api/v1/modules` | 查询全部模块状态 |
| GET | `/api/v1/modules/{module_id}/status` | 查询单个模块状态 |
| GET | `/api/v1/modules/{module_id}/logs?lines=80` | 读取日志快照 |
| WS | `/ws/v1/modules` | 接收全部模块状态更新 |
| WS | `/ws/v1/logs/{module_id}` | 接收该模块实时日志 |

三个 POST 均无请求体，不需要从配置接口取得 revision、confirm 或配置写入 token。
日志参数 `lines` 范围为 1–2000，省略时为 200。

## 2. 操作成功与失败

### 成功：HTTP 200

下面为省略部分状态字段的启动成功示例；停止、重启的结构相同，`action` 分别为 `stop`、`restart`。

```json
{
  "ok": true,
  "data": {
    "action": "start",
    "module": "tool",
    "service": "apex-tool-overlay.service",
    "status": {
      "id": "tool",
      "state": "running",
      "active_state": "active",
      "sub_state": "running",
      "result": "success",
      "error": false,
      "healthy": null
    }
  }
}
```

HTTP 200 表示操作完成并返回当时状态，驱动仍可能随后初始化失败。先处理 `data.status`，继续接收状态更新；不能只按 HTTP 200 将模块永久标为成功。

### 被阻止：HTTP 423

新后端透传 Tool Provider 的具体错误码和阻止项，例如：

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

中文界面可将 `teleop_active` 显示为“遥操正在运行，请先停止遥操，再启动或重启 Tool”。不要把所有 423 都翻译成这句话，应按 `code` 判断。

### 兼容现有后端

错误响应不保证含有 `ok` 字段，应先检查 HTTP 状态；如响应明确带 `ok:false`，也按失败处理。以下形式都需要支持：

```json
{"detail":"Permission denied"}
```

```json
{"detail":{"code":"lifecycle_operation_blocked","message":"Stop Teleop before starting/restarting Tool"}}
```

```json
{"detail":{"message":"Teleop start rejected","reason":"Robot Control must be active"}}
```

显示规则：`detail` 为字符串时直接显示；为对象时优先显示已支持的错误码翻译，否则显示 `message`，同时保留 `reason`、`blockers` 中的补充说明。未知错误码仍须显示后端文字。没有可读错误正文时，显示 HTTP 状态及通用请求失败提示，不能让非 JSON 响应导致页面异常。

| HTTP 状态 | 含义及处理 |
| --- | --- |
| 404 | 模块或资源不存在，显示返回原因 |
| 409 | 前置条件不满足或操作冲突，显示具体 `message/reason` |
| 423 | 操作被门禁阻止，显示具体 `code/message/blockers` |
| 500 | 后端执行出错，显示返回原因并提供日志入口 |
| 503 | Provider 或模块控制执行失败等，显示返回原因 |

网络断开或请求超时，没有可靠的后端处理结果时，显示“请求未完成，模块状态待确认”，恢复连接后重新查询；不要自动重复发送启动、停止或重启请求。

## 3. 操作后的状态更新

单模块 GET 返回 `{"ok":true,"data":ModuleStatus}`，全部模块 GET 返回 `{"ok":true,"data":[ModuleStatus]}`。WebSocket `/ws/v1/modules` 的帧如下：

```json
{
  "type": "module_status",
  "data": [
    {"id":"camera","state":"failed","active_state":"failed","sub_state":"failed","result":"failed","error":true,"healthy":null}
  ]
}
```

后端每轮查询完成后约等待一秒再推送。GET 中的 `ok:true` 表示查询成功，不表示查询到的模块健康。主要字段及建议显示如下：

| 字段或状态 | 页面处理 |
| --- | --- |
| `state=starting`，或旧格式 `active_state=activating` | 显示启动中，继续观察 |
| `state=running`，或旧格式 `active_state=active` | 显示进程运行；同时检查错误和容器健康字段 |
| `state=failed/degraded`、`error=true`、`container_health=unhealthy` | 显示运行异常，优先使用状态里的 `message`，提供“查看日志” |
| `state=stopped`、正常 `active_state=inactive` | 显示停止；正常 Stop 不产生运行异常提示 |
| `healthy=null` | 健康检查结果未提供，不能单独判为失败，也不代表硬件验证通过 |
| `state=unknown`、`sub_state=control-error` | 显示状态查询不可用，保留 `message`，不能声称已经停止或已经启动 |

新格式优先使用 `state`，旧响应缺少它时再结合 `active_state/sub_state/error`。异常或未知状态优先于“运行中”的展示。`service/runtime_service` 是后端执行信息，前端仍使用模块 ID 调接口。

旧 Compose 中 `sub_state=not-created` 只代表容器尚未创建，不能仅凭 `load_state=not-found` 将它当成“模块未安装”并禁用 Start。真正未安装的模块按后端实际 `state/runtime/sub_state` 组合判断。

操作结束后释放按钮忙碌状态并主动 GET 一次状态，后续继续使用状态 WebSocket；断线恢复后重新读取。关闭相同运行异常提示后不应每帧重新弹出；状态恢复后再发生新的异常可以再次提示。

## 4. 日志入口与显示边界

“查看日志”打开已有日志页并选中对应模块。`logs_url`、`status_url` 为可选字段；缺失时按模块 ID 使用第 1 节路径。返回 URL 已包含 `/api/v1`，不要再次重复拼接此前缀。

日志 GET 返回示例：

```json
{"ok":true,"data":{"module":"camera","service":"apex-camera.service","lines":80,"logs":["package 'realsense2_camera' not found"]}}
```

实时日志帧示例：

```json
{"type":"log","module":"tool","service":"apex-tool-overlay.service","line":"cannot open left CAN interface vcan0: No such device"}
```

启动请求被拒绝时，服务可能根本未执行，没有新的驱动日志；此时操作接口的错误原因应直接留在页面。启动后退出则通过状态与日志排查。当前后端没有“自动总结日志根因”的字段，前端不能自行把通用异常判断成“未上电”“缺驱动”或“硬件损坏”。

| 场景 | 页面反馈 |
| --- | --- |
| Tool 被 Teleop 门禁拒绝 | “Tool 启动失败”＋具体拒绝原因 |
| Robot 启动命令权限不足 | “Robot 启动失败”＋后端权限错误文字 |
| Camera 启动后因缺 RealSense 驱动退出 | “Camera 运行异常”；日志显示缺少 `realsense2_camera` |
| DM Tool 因 `vcan0` 不存在退出 | “Tool 运行异常”；日志显示 `No such device` |
| 启动、停止正常完成 | 状态与按钮正常更新；无需额外失败提示 |

## 5. 前端验收与后端部署说明

用模拟接口覆盖：成功启动/停止；423 结构化错误；旧后端字符串错误；409 的 `reason`；500/503；非 JSON 响应；网络断开；HTTP 200 后状态变成 failed；`healthy=null`；错误关闭与再次发生；跳转对应模块日志。

新错误码、原始 `blockers` 透传及可选 URL 字段属于本次后端源码修复，需要现场 Core 包包含修复后才能取得；旧后端可能仍返回 `lifecycle_operation_blocked` 或纯文字，前端应先兼容这两种部署。接口地址沿用现有地址，没有增加新的模块控制路由。

后端相关入口为 `apex_backend/backend.py` 的模块操作接口，及宿主控制、Provider 调用链。该错误透传修复已有本地隔离回归验证；具体现场以设备实际响应为准。
