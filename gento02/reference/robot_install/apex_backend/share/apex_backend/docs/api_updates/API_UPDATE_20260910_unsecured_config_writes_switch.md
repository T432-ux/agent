# API 更新：配置写入鉴权可回退开关

文档版本：1.1
发布日期：2026-09-10
API：`v1`
兼容性：向后兼容；2026-09-11 起现场默认改为 unsecured

## 1. 变更目的

现场局域网当前不使用配置 token，因此增加显式开关，仅绕过 PATCH、apply、
rollback 的 token 校验。当前开关默认打开；设为 `0` 可恢复 fail-closed token 模式。

本次没有改变 apply 的 423 实时安全门禁、写锁 409、请求体 413、统一错误信封、
revision 乐观锁、模块应用顺序或失败恢复。

## 2. 环境变量

```bash
APEX_CONFIG_ALLOW_UNSECURED_WRITES=1
```

| 值 | 行为 |
|---|---|
| `0` | token 模式；校验 `X-Apex-Config-Token` |
| `1` | 当前默认 unsecured 模式；三个写接口不读取 token Header |

安装器同时接受 `true/yes/on` 和 `false/no/off`，写回 `apex.env` 时规范化为
`1` 或 `0`。非法值会使安装失败。unsecured 模式仍会保留或生成一个合规的备用
token，便于以后把开关切回 `0`；运行时不会读取请求里的 token Header。手动修改后
需要重启 Backend：

```bash
sudo sed -i 's/^APEX_CONFIG_ALLOW_UNSECURED_WRITES=.*/APEX_CONFIG_ALLOW_UNSECURED_WRITES=1/' /etc/apex/apex.env
sudo apexctl restart backend
```

恢复 token 模式时把值改回 `0` 并重启。

## 3. Schema 响应

`GET /api/v1/config/schema` 的 `data.security_mode`：

| 值 | 前端行为 |
|---|---|
| `unsecured` | 写入口保持可用，不发送 token Header |
| `token` | 写入口可用，三个写请求携带 token Header |
| `writes-disabled` | token 模式配置错误，禁用三个写入口 |

`compatibility-unsecured` 继续保持废弃，不复用。

unsecured 示例：

```json
{
  "ok": true,
  "data": {
    "api_version": "1.0",
    "schema_version": 1,
    "security_mode": "unsecured",
    "schema": {}
  }
}
```

## 4. 受影响接口

| 方法 | 路径 | token 模式 | unsecured 模式 |
|---|---|---|---|
| `PATCH` | `/api/v1/config` | 校验 Header | 不读取 Header |
| `POST` | `/api/v1/config/apply` | 校验 Header | 不读取 Header，但继续执行 423 检查 |
| `POST` | `/api/v1/config/rollback` | 校验 Header | 不读取 Header |

`401 unauthorized` 和 `503 security_not_configured` 仅在 token 模式可达。

## 5. CORS 默认值

当前局域网版本的 `APEX_CORS_ALLOWED_ORIGINS` 默认值为：

```text
*
```

可信局域网外必须改为准确 Origin 白名单并重建 Backend。Origin 必须包含协议和
非默认端口，不能只写 IP。升级安装会把上一版自动生成的已知默认白名单迁移为
`*`；客户显式自定义的其他值保持不变。

## 6. 错误契约

unsecured 模式仍可能返回：

- `409 revision_conflict`；
- `409 config_operation_in_progress`；
- `413 payload_too_large`；
- `422 invalid_request`；
- `423 robot_busy`；
- `500 config_error`；
- `503 apply_failed`。

其中 `423 robot_busy` 与鉴权模式无关。Robot/Teleop 参数 apply 仍必须满足 mode、
joint input、IK input 为 0、状态新鲜并持续静止；Tool 参数仍要求 Tool service
停止。

## 7. 验收要求

- 默认未配置开关时返回 `unsecured`；
- 开关为 1、无 token Header 时 PATCH/apply/rollback 可到达业务层；
- 开关为 1 且机器人运动时 apply 仍返回 423；
- 开关恢复为 0 后，无 Header 返回 401；
- Schema 在开关为 1 时返回 `unsecured`，前端不禁用写入口；
- 显式配置 Origin 白名单后，非白名单 Origin 的浏览器预检被拒绝。
