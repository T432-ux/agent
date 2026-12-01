# API 更新：CORS 与 Pro Robot IP 默认值

文档版本：1.0
发布日期：2026-09-11
API：`v1`
适用版本：`v1.0.8.53pro-1`

## 1. 更新摘要

- `APEX_CORS_ALLOWED_ORIGINS` 默认值改为 `*`；
- 所有 Pro 臂型的 Robot IP 默认值改为 `6.6.7.190`；
- 两项均为默认值调整，不覆盖客户显式配置；
- 配置写入 token/unsecured 模式、423 安全门禁、409 写锁、413 上限、revision
  乐观锁、模块应用顺序和失败恢复均未改变。

## 2. CORS

默认配置：

```bash
APEX_CORS_ALLOWED_ORIGINS=*
```

Backend 对应 `allow_origins=["*"]`、`allow_methods=["*"]`、
`allow_headers=["*"]`、`allow_credentials=false`。升级时，如果
`apex.env` 中仍是 `v1.0.8.53pro` 自动写入的上一版默认白名单，安装器会迁移为
`*`；客户设置的其他 Origin 值保持不变。

部署到非隔离网络时，应显式改成逗号分隔的准确 Origin 白名单并重启 Backend。

## 3. Pro Robot IP

新安装或没有既有 Robot IP 时，Pro 默认显示：

```text
Enter robot IP [6.6.7.190]:
```

优先级从高到低：

1. `--robot-ip`；
2. `APEX_ROBOT_IP` 环境变量；
3. 安装交互中客户新输入的非空值；
4. `/etc/apex/apex.env` 已有值（交互直接回车时保留）；
5. Pro 默认值 `6.6.7.190`。

因此客户安装时输入的其他合法 IPv4 地址仍会保存并生效。最终值会写入
`APEX_ROBOT_IP`，并同步到 Pro Robot Control 的 `robot_ip` 参数。

已存在的 `~/.tj_config/apex/config.yaml` 属于客户持久化配置，升级时不会因
默认值变化而强制改写。因此 `GET /config` 可能继续返回历史值；
`GET /config/schema` 中的 `default` 才表示当前版本默认值。

## 4. 验收要求

- 无 CORS 环境配置时，Schema 和 Backend Connect 的跨 Origin 请求可通过预检；
- 上一版自动白名单升级后迁移为 `*`；
- 客户自定义 CORS 值升级后保持不变；
- Pro 新安装直接回车得到 `6.6.7.190`；
- Pro 安装时输入其他合法 IP 后，`apex.env` 和 Robot Control 参数均使用输入值；
- Gento 的默认 Robot IP 推导逻辑保持不变。
