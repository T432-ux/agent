# Apex 统一配置——前端待确认问题回复

更新时间：2026-09-10
对应 Backend Schema：v1
对应问题文档：`APEX_CONFIG_FRONTEND_OPEN_QUESTIONS.md`

本文严格区分三种状态：

- **已实现**：前端现在可以按此接入。
- **当前约定**：API v1 的稳定行为，前端可依赖。
- **Backend 待补**：当前代码尚不具备，前端不能假设已经支持。

## 先给结论

前端可以开始实现以下完整主流程：

1. `GET /api/v1/config/schema`；
2. `GET /api/v1/config`；
3. `POST /api/v1/config/validate`；
4. `PATCH /api/v1/config`；
5. 根据 PATCH 返回的 `pending_restart` 调用 `GET /api/v1/config/apply-readiness`；
6. `ready=true` 后二次确认并 `POST /api/v1/config/apply`；
7. 若 readiness/apply 返回 blockers 或 423，完成安全准备后重新检查；
8. 若响应含 `result.scheduled_after_response=["backend"]`，进入 Backend 重连流程。

第一版前端不要等待以下尚未实现的能力：配置 WebSocket 推送、history 详情对比、
审计 client ID、ETag、异步 apply job。完整动态表单所需的 `default`、数组标签和
显式排序元数据已补齐。

---

## A. Schema 接口契约

### A1. 响应结构

**已实现。** 返回结构如下，JSON Schema 位于 `data.schema`，不是直接放在
`data`：

```json
{
  "ok": true,
  "data": {
    "api_version": "1.0",
    "schema_version": 1,
    "security_mode": "unsecured",
    "schema": {
      "$schema": "http://json-schema.org/draft-07/schema#",
      "$id": "urn:gento:apex:config-patch:v1",
      "type": "object",
      "properties": {}
    }
  }
}
```

`security_mode` 当前有三个取值，现场默认返回 `unsecured`：

- `token`：写接口要求 `X-Apex-Config-Token`。
- `writes-disabled`：token 缺失或非法，写接口全部返回 503。
- `unsecured`：`APEX_CONFIG_ALLOW_UNSECURED_WRITES=1`，写接口跳过 token，但安全
  apply、并发、体积和 revision 约束完全保留。

### A2. Schema 分段、分组和顺序

**已实现部分能力。** Backend 返回一棵完整 Schema，顶层为：

```text
deployment
active_profile
camera
tools
extensions
```

每个对象继续通过 `properties` 嵌套，例如 Pro 的 `active_profile` 包含
`robot_control / teleop / qp_control`。前端应递归渲染对象，并以每个对象的
`title` 作为分组标题。

当前没有 `x-group`、`x-section`；每个对象已提供
`x-order: ["field_a", "field_b"]`。前端按 `x-order` 渲染，并对未来未知的
`x-*` 字段保持忽略兼容。

### A3. 默认值

**已实现。** `GET /api/v1/config` 返回当前所有有效值；前端打开页面时
必须使用这些值填表，不能用 Schema 默认值覆盖。

PATCH 中某字段为 `null` 时，Backend 会恢复该字段在当前 Backend 版本、当前
平台/型号下的默认值。当前 Schema 已为所有可编辑叶子提供 `default`，前端可在
确认框预览；提交后仍以 PATCH/GET 返回的新值刷新页面。

### A4. 数组项标签

**已实现 `x-item-labels`。** 已确认的顺序如下：

- 左臂 K/D：`Joint1_L` 至 `Joint7_L`。
- 右臂 K/D：`Joint1_R` 至 `Joint7_R`。
- `home_joints`、`home_velocity_limits`、`home_acceleration_limits`：前 7 项为
  `Joint1_L..Joint7_L`，后 7 项为 `Joint1_R..Joint7_R`。
- `tool_parameters.left/right`：
  `mass, mcp_x, mcp_y, mcp_z, inertia_xx, inertia_xy, inertia_xz, inertia_yy, inertia_yz, inertia_zz`。
- Gento `body_pd` 使用 `BodyJoint1..BodyJoint6` 稳定序号；它不代表物理关节名称。

### A5. 条件字段

**已实现，采用按当前上下文动态返回 Schema，不使用 `oneOf/if-then`。**

- Pro 与 Gento 返回不同的 `active_profile` 结构。
- 命名支架下 `deployment.stand.x-read-only=true`。
- 当前型号以 `_user` 结尾时 `x-read-only=false`。
- 平台或型号切换成功后，前端必须重新 GET Schema 和 Config。

前端不需要、也不应根据型号名称自己拼出 Robot/Teleop/QP 字段。

### A6. 枚举和型号

`deployment.robot_model` 是 `enum`。当前 `x-models-by-platform` 结构为：

```json
{
  "pro": ["pro_m6s_696_new"],
  "gento": ["Gento_luna_v2", "Gento_luna_v3_615", "Gento_luna_v3_680", "Gento_luna_v3_750", "Gento_skye_v1", "Gento_skye_v2_920"]
}
```

实际 Pro 数组包含所有臂型与支架组合。平台 key 只有 `pro`、`gento`。

当前 `enumNames` 与 `enum` 相同，尚未提供机器人型号中文显示名。前端可原样显示，
以后由 Backend Schema 补充中文 `enumNames`。

Schema `$id` 当前只包含 schema version，不包含当前型号。缓存键必须使用：

```text
api_version + schema_version + data.schema.x-active-context.robot_platform
+ data.schema.x-active-context.robot_model
```

更简单可靠的方式是每次进入配置页和切换型号后重新 GET Schema；当前没有 ETag。

### A7. deprecated 和字段版本

`x-field-version` 位于对应字段或对象 Schema 节点上，值为该字段首次出现的整数
schema version。当前没有 deprecated 字段。

以后字段废弃时，约定在旧字段自己的 Schema 节点上返回：

```json
{
  "deprecated": true,
  "x-replaced-by": "active_profile.robot_control.new_field"
}
```

前端应灰显并展示迁移提示，不应把旧字段从已有 revision 中删除。

---

## B. 写接口返回体

### B1. PATCH 返回体

**已实现。** 有实际变化时：

```json
{
  "ok": true,
  "data": {
    "revision": 24,
    "changed_paths": ["profiles.pro.m6s_696.teleop.arm_length_scale"],
    "affected_modules": ["teleop"],
    "pending_restart": ["teleop"]
  }
}
```

前端直接使用返回的新 `revision` 调用 apply，不需要额外 GET。

无变化时当前返回：

```json
{
  "ok": true,
  "data": {
    "revision": 23,
    "changed_paths": [],
    "affected_modules": [],
    "pending_restart": []
  }
}
```

无变化不会创建 revision，也不会重启；`affected_modules` 明确返回空数组。

### B2. apply 返回体和执行语义

**当前 apply 是同步执行。** Robot/Teleop/Camera/Tool 的 stop/restart/start 完成后
才返回 HTTP 响应。Backend 自身不会在响应前停止，而是在响应发送后通过
BackgroundTask 重启。

成功示例：

```json
{
  "ok": true,
  "data": {
    "revision": 24,
    "modules": ["robot", "teleop", "backend"],
    "result": {
      "applied": ["robot", "teleop"],
      "failed": [],
      "deferred": ["backend"],
      "skipped": [],
      "scheduled_after_response": ["backend"]
    },
    "state": {
      "applied_revision": 23,
      "candidate_revision": 24,
      "pending_modules": ["backend"]
    }
  }
}
```

如果不需要重启 Backend，成功后 `pending_modules=[]` 且
`applied_revision=revision`。

前端规则：

- 请求超时建议暂设 **360 秒**，因为多个 systemd 服务按安全顺序串行操作。
- PATCH 后查询 `GET /api/v1/config/apply-readiness`；`ready=false` 时展示
  `blockers[]` 并禁用确认，`ready=true` 才允许 apply。
- 显示 apply 请求中的 loading，不需要轮询 apply job；Backend 会在 apply 内再次
  检查安全状态，因此前端必须处理状态瞬变导致的 423。
- 收到 `scheduled_after_response` 包含 `backend` 时，立即显示“Backend 正在重启”，
  断线后指数退避重连；重连成功后重新 GET Config。
- 不要根据 DDS 字段名猜是否重连，以 apply 响应为准。

同一 revision 在已经没有 `pending_restart` 时重复 apply 不会重复重启模块，可视为
幂等成功。但 Backend 重启仍处于 pending 时不要自动重复提交，以免重复安排重启。

### B3. rollback

**已实现。** 返回一个新 revision：

```json
{
  "ok": true,
  "data": {
    "revision": 25,
    "restored_from_revision": 20,
    "changed_paths": [],
    "pending_restart": ["robot"]
  }
}
```

rollback 只保存并生成新 revision，**不会自动 apply**。前端仍需二次确认后调用
`POST /api/v1/config/apply`。

### B4. history

**当前结构：**

```json
{
  "ok": true,
  "data": [
    {"revision": 25, "schema_version": 1, "robot_model": "Gento_skye_v1", "current": true},
    {"revision": 24, "schema_version": 1, "robot_model": "Gento_skye_v1", "file": "config-000024.yaml"}
  ]
}
```

当前不分页，不含时间、摘要、操作者，也没有按 revision 获取完整配置的接口。
第一版前端可实现 revision 列表和 rollback，不实现历史 diff。

### B5. 503 apply 失败

当前失败信封为 FastAPI 标准形式：

```json
{
  "detail": {
    "code": "apply_failed",
    "message": "Module restart failed; previous runtime configuration restored",
    "failed": [
      {"module": "robot", "stage": "restart", "error": "..."}
    ],
    "restored_revision": 23,
    "recovery": {
      "applied": ["robot"],
      "failed": [],
      "deferred": [],
      "skipped": []
    }
  }
}
```

`failed` 是首次应用失败项，`recovery` 是恢复旧运行时后的模块操作结果。响应不直接
附 journal 日志；需要时使用现有模块日志接口查看。

---

## C. 模块标识与路径

### C1/C2. 模块表

| 模块 id | 显示名 | systemd service |
|---|---|---|
| `robot` | Robot Control | `apex-robot.service` |
| `teleop` | Teleop + Replay | `apex-teleop.service` |
| `camera` | Camera | `apex-camera.service` |
| `tool` | Tool | `apex-tool.service` |
| `backend` | Apex Backend | `apex-backend.service` |
| `dnsmasq` | DNSMasq DHCP | `apex-dnsmasq.service` |

统一配置当前会返回的 id 为 `robot / teleop / camera / tool / backend`；尚无统一配置
字段会触发 `dnsmasq`。

- `pending_restart`：模块 id。
- `affected_modules`：模块 id。
- `x-restart-modules`：模块 id。
- `restart_required`：systemd service 名，仅用于展示；前端不能提交 service 名。

### C3. 错误路径映射

稳定映射规则如下：

1. `deployment.* / camera.* / tools.* / extensions.*` 与 Schema 路径相同。
2. `profiles.<platform>.<active_model>.*` 映射到 Schema 的 `active_profile.*`。
3. `path[index]` 映射到数组字段及对应下标。

例如：

```text
profiles.pro.m6s_696.robot_control.tool_parameters.left[3]
→ active_profile.robot_control.tool_parameters.left，第 4 项
```

前端从 GET Config 的 `active.robot_platform` 和 `active.arm_model` 得到需要剥离的
profile 前缀。当前不提供 `x-config-path`，上述规则作为 API v1 契约。

---

## D. 切换平台和型号

### D1. 切换 Pro 型号

问题中的结构正确，完整请求为：

```json
{
  "base_revision": 23,
  "schema_version": 1,
  "expected_robot_model": "pro_m6s_696_new",
  "patch": {
    "deployment": {
      "robot_model": "pro_m3s_615_new"
    }
  }
}
```

成功后重新 GET Schema 和 Config，再编辑新型号的 `active_profile`。

### D2. 切到 user 支架

```json
{
  "base_revision": 23,
  "schema_version": 1,
  "expected_robot_model": "pro_m6s_696_new",
  "patch": {
    "deployment": {
      "robot_model": "pro_m6s_696_user",
      "stand": {
        "shoulder_width_m": 0.52,
        "height_m": 1.18
      }
    }
  }
}
```

两项单位均为 m，必须与 `robot_model` 在同一个 `deployment` patch 中提交。

### D3. 旧型号 profile

会保留。`config.yaml` 同时保存所有已支持型号的 profile。切到其他型号不会覆盖旧
型号调参，之后切回仍使用原值。

### D4. 平台、tool 和 teleop mode

Pro 与 Gento 互切时，`robot_platform` 和匹配的 `robot_model` 必须在同一个 patch：

```json
{
  "base_revision": 23,
  "schema_version": 1,
  "expected_robot_model": "pro_m6s_696_new",
  "patch": {
    "deployment": {
      "robot_platform": "gento",
      "robot_model": "Gento_skye_v1"
    }
  }
}
```

成功后重新 GET Schema/Config，再编辑 Gento active profile。

`tool_type`、`teleop_mode` 也通过 `deployment` patch 修改，但不改变 Schema 结构，
不要求拆成型号切换流程。它们当前都会影响 `tool` 和 `teleop` 模块。

---

## E. 鉴权与 CORS

### E1. token 来源

当前没有、也不会提供“从 Backend 读取明文 token”的接口。token 由装机/部署侧通过
环境变量 `APEX_CONFIG_API_TOKEN` 下发，安装脚本保存到 `/etc/apex/apex.env`，
Backend 重启后生效。

前端凭据必须通过现场部署流程、设备配对流程或操作员手动录入获得。当前项目尚未
实现设备配对协议；token 模式下 token 缺失或非法时 Schema 返回
`writes-disabled`。`unsecured` 模式不要求配对 token。

### E2. 前端存储

约定优先级：

1. Electron/桌面应用使用系统凭据库；
2. 无凭据库时仅保存在进程内存，应用退出即清除；
3. 不允许存 localStorage、URL、普通配置文件、日志或错误上报。

### E3. 格式与轮换

安装脚本会生成 32 字节随机值的 64 位 hex；Backend 只接受 43–128 位
base64url/hex。轮换方式是更新
`APEX_CONFIG_API_TOKEN` 并重启 Backend；当前没有在线轮换接口。

### E4. 401（仅 token 模式）

当前响应是统一对象：

```json
{"detail":{"code":"unauthorized","message":"Missing or invalid X-Apex-Config-Token"}}
```

### E5. CORS

当前 Backend 默认配置为：

```text
allow_origins = ["*"]
allow_methods = ["*"]
allow_headers = ["*"]
allow_credentials = false
```

`allow_origins` 可通过 `APEX_CORS_ALLOWED_ORIGINS` 改为逗号分隔白名单。preflight 允许 `X-Apex-Config-Token`，前端使用 Fetch
`credentials: "omit"`，不依赖 Cookie。

现场前端地址固定时应设置 Origin 白名单，并用设备防火墙限制 8080 来源网段。

### E6. writes-disabled 模式

`writes-disabled` 下必须禁止保存、应用和回滚。建议文案：

> 当前设备未正确配置写入凭据，配置修改已被 Backend 禁用。请由管理员修复设备
> token 后重启 Backend。

---

## F. 错误码和错误信封

### F1. 当前业务错误码

| HTTP | `detail.code` | 含义 |
|---:|---|---|
| 400 | `invalid_request` | 配置字段、类型、范围、交叉约束、未知字段错误 |
| 400 | `confirmation_required` | apply 未明确传 `confirm=true` |
| 401 | `unauthorized` | 仅 token 模式：token 缺失或错误 |
| 409 | `revision_conflict` | revision、expected robot model 或 schema version 已变化 |
| 409 | `config_operation_in_progress` | 另一配置写操作正在执行 |
| 413 | `payload_too_large` | 配置请求超过部署 body 上限 |
| 422 | `invalid_request` | 请求体无法按接口模型解析 |
| 423 | `robot_busy` | apply 实时安全门禁不通过 |
| 500 | `config_error` | 配置文件、迁移、生成目录等内部错误 |
| 503 | `security_not_configured` | 仅 token 模式：设备 token 缺失或格式非法，写入关闭 |
| 503 | `apply_failed` | 模块应用失败，已尝试恢复旧运行时 |

### F2. 失败信封

配置管理器产生的业务错误统一使用：

```json
{
  "detail": {
    "code": "invalid_request",
    "message": "Configuration validation failed",
    "errors": []
  }
}
```

上述配置 API 错误均以对象 `detail` 返回；字段级问题放在 `errors[]`。

### F3. 运动期拒绝

**已实现。** `GET /api/v1/config/apply-readiness` 检查待应用模块。Robot/Teleop
要求 mode、joint input、IK input 均为 0，Go Home/回放停止、反馈新鲜，且所有
关节速度连续至少 1 秒低于默认 0.02 rad/s；Tool 要求 Tool service 停止。apply
会重新检查，失败返回 423 `robot_busy`，不会激活 revision 或重启模块。

### F4. 多字段错误

配置字段校验会尽量收集并返回全量 `errors[]`，不是只返回首个。数组长度错误和
各数组项类型错误可能同时出现。请求模型本身无法解析时走 FastAPI 422。

---

## G. 其他实现问题

### G1. apply 前影响预览

编辑阶段使用 validate 返回的 `affected_modules/restart_required` 做预览。PATCH
内部会基于同一 `base_revision` 再次完整校验；PATCH 成功后，以 PATCH 返回的
`revision` 和 `pending_restart` 为最终依据。

点 apply 前无需再次 validate，但必须确认当前页面保存的 revision 等于准备 apply
的 revision，并查询 apply-readiness。apply 本身仍会检查 revision 和实时安全
状态，不一致返回 409，不安全返回 423。

### G2. 多客户端和推送

当前 `/ws/v1/events` 只推送模块状态和 Control 状态，不包含配置 revision 事件。
另一个客户端修改配置后，本页面不会主动收到通知；下一次 GET 或写操作的 409 才会
发现。

第一版可在进入页面、窗口重新获得焦点以及本客户端操作完成后 GET Config。若需要
实时协同，再由 Backend 增加 `config_changed` 事件。

### G3. 审计 client 标识

配置写请求当前没有 `client_id`，history 也没有操作者审计信息。`backend_connect`
中的 client_id 不会自动关联配置请求。该能力尚未实现，前端现在不要发送自定义
审计字段。

### G4. 请求约束

Backend 对配置 POST/PATCH/PUT 设置默认 256 KiB HTTP Body 上限，超限返回 413；
磁盘完整 `config.yaml` 仍有独立 2 MiB 读取上限。建议前端：GET/validate/PATCH
30 秒超时，apply 360 秒超时，并始终只发送稀疏 patch。

### G5. OpenAPI

路由和请求模型会出现在 `/openapi.json`，但响应目前使用通用 dict，动态 JSON
Schema 和完整错误 response model 不会被 OpenAPI 完整描述。因此现阶段：

- 请求字段可以参考 OpenAPI；
- 动态表单以运行时 `GET /api/v1/config/schema` 为准；
- 返回体以本文和实际接口为准。

### G6. Schema 缓存

当前无 ETag/条件请求。每次进入配置页、Backend 重连以及平台/型号切换后重新 GET。
单次页面生命周期内可用 A6 的组合键做内存缓存。

### G7. 数值精度

Backend 使用 Python/ROS `float64`，验证有限值和范围，不做十进制定点化或四舍五入。
整数 number 会在需要 ROS double 的字段中归一化为浮点数。

前端应保留输入框的十进制文本用于显示，提交时转换为 JSON number；不要在 UI 中
主动计算 `0.1 + 0.2` 后把长尾直接显示给用户。显示精度由单位和字段 UI 规则决定，
不能改变提交值的物理含义。

### G8. history、升级和跨版本 rollback

`config.yaml`、`history/`、`generated/revisions/` 位于客户配置目录，正常 deb 升级
不会删除。rollback 不会直接运行旧版本生成的 YAML，而是：

1. 读取历史逻辑配置；
2. 迁移到当前 schema；
3. 用当前 Backend 渲染新的运行时文件；
4. 保存为一个新 revision；
5. 等待客户 apply。

因此支持有迁移链的跨版本回滚。缺少迁移函数、历史 schema 比当前 Backend 更新、
或历史配置不再合法时会安全失败，不会直接加载旧运行时文件。

---

## Backend 后续增强清单

按前端阻塞程度排序：

1. 配置 revision WebSocket 事件。
2. history 时间、摘要、操作者、详情和分页。
3. client ID 与审计链路。
4. 平台化 TLS、用户身份、RBAC、设备 token 在线轮换。
5. 多 Uvicorn worker 部署时的跨进程配置操作锁。

以上不阻塞当前受信任、隔离局域网 MVP；平台化前必须完成第 2–4 项的安全设计。
