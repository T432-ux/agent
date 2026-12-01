# API 更新：Pro 录制话题白名单

文档版本：1.0
发布日期：2026-09-15
API：`v1`
适用软件版本：Apex `1.0.8.55pro`
适用 API / Schema：HTTP API `v1`，Config Schema `1`
基础文档：[Apex Unified Backend API v1](../API.md)

## 1. 更新摘要

统一配置新增 Pro 数据录制话题白名单。该配置直接覆盖
`data_bag_recorder` 的 ROS 参数，不是只供前端展示的元数据。

配置路径：

```text
recording.pro.allowed_topics
recording.pro.global_topics
```

修改后影响模块为 `teleop`。Apply 会重建 Teleop 容器，使新的录制节点加载当前
revision 生成的 `recording_playback.yaml`。

## 2. Schema

| 字段 | 类型 | 约束 | 含义 |
|---|---|---|---|
| `recording.pro.allowed_topics` | `string[]` | 1..128、唯一、规范化绝对 ROS topic | 允许写入数据 MCAP 的话题 |
| `recording.pro.global_topics` | `string[]` | 0..32、唯一、必须是 `allowed_topics` 子集 | 不自动添加 ROS namespace 的全局话题 |

话题格式示例：`/control/ik_request`。不接受相对名称、`//`、尾部 `/`、空格、通配符
或重复项。

## 3. 请求示例

```json
{
  "base_revision": 12,
  "schema_version": 1,
  "expected_robot_model": "pro_m6s_696_new",
  "patch": {
    "recording": {
      "pro": {
        "allowed_topics": [
          "/joint_states",
          "/control/ik_request",
          "/customer/trigger"
        ],
        "global_topics": [
          "/customer/trigger"
        ]
      }
    }
  }
}
```

先将该请求发送到 `POST /api/v1/config/validate`，确认结果后把同一请求发送到
`PATCH /api/v1/config`，最后按现有流程调用 `POST /api/v1/config/apply`。

## 4. Validate/PATCH 响应要点

```json
{
  "ok": true,
  "data": {
    "changed_paths": [
      "recording.pro.allowed_topics",
      "recording.pro.global_topics"
    ],
    "affected_modules": ["teleop"],
    "restart_required": true
  }
}
```

错误仍使用统一错误信封。字段级错误的 `details.errors[].path` 会指向数组或数组元素，
例如 `recording.pro.global_topics[0]`。

## 5. 运行时映射

```text
config.yaml
  -> generated/revisions/<N>/recording_playback.yaml
  -> generated/current 原子切换到 <N>
  -> Teleop 重建
  -> 包内 recording_playback.yaml 先加载
  -> revision recording_playback.yaml 后加载并覆盖 allowed_topics/global_topics
  -> data_bag_recorder 仅订阅实际存在的白名单话题
```

`global_topics` 中的话题保持原绝对名称；其他 `allowed_topics` 会按
`deployment.ros.namespace` 解析。录制开始请求仍可从白名单中选择子集，但不能绕过
该白名单。

## 6. 兼容性

- 旧 `config.yaml` 缺少 `recording` 时，Backend 以当前安装版本的默认白名单补齐，不覆盖
  其他客户配置；schema version 保持 `1`。
- Gento 当前没有 Pro 的 `recorder/control` 录制链；Schema 用
  `x-applicable-platforms=["pro"]` 标识该组仅适用于 Pro。
- 接口路径、revision 乐观锁、423 Apply 安全门禁、写锁、请求体限制和 Backend 重连约定
  均不变。

## 7. 前端接入要求

前端从实时 `GET /api/v1/config/schema` 渲染数组，不要在代码中复制默认白名单。提交前应：

1. 去除前后空白；
2. 提示必须以 `/` 开头；
3. 阻止重复项；
4. 保证 `global_topics` 是 `allowed_topics` 的子集；
5. Apply 成功后重新读取 `GET /api/v1/config`，以 Backend 返回值为准。

## 8. 通用协议与认证

- Base URL：`http://<robot-host>:8080`
- Content-Type：带请求体的接口使用 `application/json`；成功响应为 JSON。
- `GET /api/v1/config`、`GET /api/v1/config/schema` 和
  `POST /api/v1/config/validate` 不需要 token。
- `PATCH /api/v1/config` 与 `POST /api/v1/config/apply` 仅在
  `security_mode=token` 时要求 `X-Apex-Config-Token`；默认可信局域网模式为
  unsecured。
- 所有接口均无 path/query 参数。

## 9. Endpoint 合同

### `GET /api/v1/config/schema`

用途：获取实时 JSON Schema。无请求体。成功为 `200`，
`data.schema.properties.recording.properties.pro` 包含两个数组字段及约束；同步只读，
建议超时 30 秒。

### `GET /api/v1/config`

用途：读取当前白名单与 revision 状态。无请求体。成功为 `200`：

```json
{
  "ok": true,
  "data": {
    "revision": 12,
    "config": {
      "recording": {
        "pro": {
          "allowed_topics": ["/joint_states", "/control/ik_request"],
          "global_topics": []
        }
      }
    },
    "pending_restart": []
  }
}
```

同步只读，建议超时 30 秒。

### `POST /api/v1/config/validate`

用途：无副作用校验第 3 节请求。Header：`Content-Type: application/json`。成功为
`200`，返回第 4 节结构；同步完成，建议超时 30 秒。

### `PATCH /api/v1/config`

用途：保存第 3 节请求、生成新 revision，不立即重启。Header：
`Content-Type: application/json`，token 模式另带 `X-Apex-Config-Token`。成功为
`200`：

```json
{
  "ok": true,
  "data": {
    "revision": 13,
    "changed_paths": ["recording.pro.allowed_topics"],
    "affected_modules": ["teleop"],
    "pending_restart": ["teleop"]
  }
}
```

同步完成，建议超时 30 秒。

### `POST /api/v1/config/apply`

用途：应用已保存 revision。Header 同 PATCH。请求：

```json
{"revision":13,"confirm":true}
```

成功为 `200`，`data.result.applied` 包含 `teleop` 且
`data.state.pending_modules=[]`。操作同步重建 Teleop，客户端超时应至少 360 秒；
超时后先 GET Config，不要直接重复 apply。

## 10. 错误合同、兼容与验证

| HTTP | code | 触发条件 |
|---|---|---|
| 400 | `invalid_request` / `confirmation_required` | topic 格式、数量、subset 或 confirm 非法 |
| 401 | `unauthorized` | token 模式凭据缺失或错误 |
| 409 | `revision_conflict` / `config_operation_in_progress` | revision 冲突或已有写操作 |
| 423 | `robot_busy` | Apply 实时安全门禁未通过 |
| 503 | `apply_failed` | Teleop 重建失败且已恢复上一 runtime |

错误示例：

```json
{
  "detail": {
    "code": "invalid_request",
    "message": "Configuration validation failed",
    "errors": [{
      "path": "recording.pro.global_topics[0]",
      "message": "全局话题必须同时包含在 allowed_topics 中",
      "code": "subset"
    }]
  }
}
```

- 兼容：旧配置缺少 `recording` 时迁移器补入默认值；无变化 patch 不增加 revision。
- 已实现：Schema、验证、renderer、Teleop restart 与 launch 参数覆盖。
- 不支持：Gento 平台的 Pro recorder control 链。
- 验证：`test/test_unified_config.py` 覆盖迁移、Schema、validation、render 与 no-op；
  `test/test_api_smoke.py` 覆盖接口 envelope；launch 参数顺序由 packaging test 覆盖。
