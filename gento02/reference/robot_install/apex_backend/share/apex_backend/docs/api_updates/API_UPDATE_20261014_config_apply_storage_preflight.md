# 配置应用：录像目录同步预检查

- 文档版本：1.0
- 日期：2026-10-14
- 适用软件：Core 1.1.7.1 / Apex Backend 当前修复源码；配置 API 1.0、schema 1。
- 基线：[docs/API.md](../API.md)。
- 状态：本文行为已实现并完成隔离验证。现场须安装包含本次 Backend 修复的
  Core；仅核对相同的 1.1.7.1 版本号不足以确认 payload。现场手动准备目录后的
  恢复不等同于本修复已安装；正式发布及现场验收结果见对应发布 evidence/handoff。

## 变更与兼容性

Backend 需要自身重启的配置应用，现在先同步准备 candidate 的录制存储权限，
随后才应用其他模块并返回原有成功响应。新目录的 setgid 初始化由固定命令的
`apex-recording-storage.service` 执行，不启动容器，不修改 Camera 账户，不放宽
长期 host-control 的 `RestrictSUIDSGID=true`。

准备失败走已有事务回退：恢复上一 applied revision 的运行文件，保留保存的
新配置及 pending 状态，返回真实失败，不安排自身重启。文件系统准备可能已经
创建新目录；事务回退不删除目录、录制数据或历史 bag。

路由、请求、成功响应和 WebSocket 日志帧不变。原上位机 1.1.0.1 不需升级。
配置仅保存成功不代表已运行；含 deferred Backend 的 HTTP 200 也不代表重启完成。
本次没有新增公共 API、心跳或异步任务协议。

## 认证、格式与通用限制

- 请求/响应：`application/json`；建议 `Accept: application/json`。
- 写接口默认允许受信任现场 LAN 中无 token 操作。
- `APEX_CONFIG_ALLOW_UNSECURED_WRITES=0` 时，Apply 必须携带
  `X-Apex-Config-Token`。缺失/错误返回 401 `unauthorized`；服务器 token 未配置
  或不合法返回 503 `security_not_configured`。读取接口无需 token。
- 请求体上限沿用现有 256 KiB；写操作在同一 Backend 进程内串行。
- 不在日志或抓取摘录中暴露 token。示例不包含真实凭据。

## POST /api/v1/config/apply

### 用途与参数

应用当前已保存 revision。Header 见上节；无 path/query 参数。
Body 字段：`revision` 为整数且 >=1，必须等于当前 revision；`confirm` 为布尔值，
默认 false，只有 true 才允许应用。

```json
{"revision":32,"confirm":true}
```

### 成功：HTTP 200

保持 `{ok:true,data:{revision,modules,result,state}}`。`result` 包含 `applied`、
`failed`、`deferred`、`skipped`、`previously_active`；有 Backend 延迟重启时
还包含 `scheduled_after_response:["backend"]`。`state` 保持现有 applied/pending
状态对象，可能仍指向上一 revision；新 Backend 初始化完成后才确认整批配置。
以下是成功响应示例，inactive 模块不会被本次应用自动启动：

```json
{
  "ok":true,
  "data":{
    "revision":32,
    "modules":["teleop","camera","backend"],
    "result":{
      "applied":["teleop","camera"],"failed":[],"deferred":["backend"],
      "skipped":[{"module":"teleop","reason":"service_inactive"},
                 {"module":"camera","reason":"service_inactive"}],
      "previously_active":[],"scheduled_after_response":["backend"]
    },
    "state":{"applied_revision":31,"pending_modules":["teleop","camera","backend"],
             "candidate_revision":32,"migration_notes":[]}
  }
}
```

### 失败状态与示例

| HTTP | code / 类型 | 行为 |
|---|---|---|
| 400 | confirmation_required | 未确认，不应用 |
| 401 | unauthorized | token 模式凭据错误，不应用 |
| 409 | revision_conflict / config_operation_in_progress | revision 过期或另一写操作在执行 |
| 422 | FastAPI 请求校验错误 | 请求字段/类型不合法 |
| 423 | robot_busy | 安全状态不满足，不激活运行配置 |
| 503 | security_not_configured | token 模式未配置安全凭据 |
| 503 | apply_failed | 准备或模块操作失败，恢复上一运行配置 |

新增失败阶段沿用现有错误 envelope，不伪报重启成功：

```json
{
  "detail":{
    "code":"apply_failed",
    "message":"Module restart failed; previous runtime configuration restored",
    "failed":[{"module":"backend","stage":"storage_prepare",
               "error":"storage preparation failed"}],
    "restored_revision":31,
    "recovery":{"applied":[],"failed":[],"skipped":[]}
  }
}
```

`error` 为实际 executor 错误，不固定为示例文本。准备失败前尚未重启物理模块，
recovery 不会为此启动 Robot、Teleop 或 Tool。现有 Robot/Tool 安全检查保持有效。

### 时序、超时与重连

权限准备同步执行：initializer 最长 45 秒，host-control 调用上限 50 秒，Backend
等待上限 55 秒；这些是该准备步骤的上限，不是整个 Apply 或重连的 SLA。
之后保留真实模块重启、必要就绪、优雅退出和录像 finalize 等待。
Backend 自身重启在响应发出后执行，原连接可能断开。

HTTP 200 后应等待健康接口恢复，再读取配置，核验目标 `applied_revision` 和
`pending_restart`，而非只看弹窗文字或原 Backend 仍健康。不要重复 Apply。
后续自身重启的其他异步失败处理仍沿用既有实现；本文不声称所有异步故障都有新通知。

## GET /api/v1/config

用途：读取保存配置、运行确认状态，供重连后原 UI 重新加载。无请求体、path/query
参数；无需认证。成功 HTTP 200，沿用 `{ok:true,data:<snapshot>}`，snapshot 包括
`schema_version`、`revision`、`applied_revision`、`active`、`config`、
`pending_restart`、`migration_notes` 等现有字段。示例为关键字段摘录，非新精简 schema：

```json
{"ok":true,"data":{"revision":32,"applied_revision":32,"pending_restart":[],
 "config":{"storage":{"bag_storage_root":"/home/nvidia/BAG_STORAGE1"}}}}
```

读取失败沿用 `detail:{code,message,errors,...}` 的 ConfigManager 错误；状态码由
实际读写/校验错误决定，例如 500 `config_error`。读取同步返回，不触发应用
或物理模块操作。恢复确认前显示已保存但 pending 的 revision 是允许的状态。

## 验证与迁移边界

- 定向隔离测试：准备失败 HTTP 503、旧 runtime 恢复、无后台重启、保存值保留；
  配置分组的执行顺序和既有 success/deferred 语义；固定初始化命令与真实失败传播。
- 实际隔离 systemd：同一 `RestrictSUIDSGID=true` 调用者直接初始化 setgid 失败；
  调用固定 initializer 成功且目录 2770。没有操作生产物理模块。
- 两台现场的旧失败证据均涉及新录制目录；并非所有配置字段固有故障。
  已保存但未应用的录制目录会继续进入以后 Apply 的 pending 集合。
- 正式包和原 UI 验收必须使用包含本次修复的确切 Core payload，并记录现场结果。
  不同硬件字段的实际生效未逐项实测，不能由隔离测试替代。
- 不修改 Frontend/Camera/Tool/Runtime；保留此前录像、日志和锁范围修复。
