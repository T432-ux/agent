# API 更新：tj_config Bag 存储根目录

文档版本：1.0
发布日期：2026-09-11
API：`v1`
适用版本：`v1.0.8.53pro-3`

## 1. 更新摘要

统一配置新增 `storage.bag_storage_root`，前端可以通过既有配置 API 修改 Bag
存储根目录。该值统一控制：

- `data_bag_recorder` 的 `${bag_storage_root}/recorded_bags` 写入目录；
- Backend 的回放 Bag 枚举和信息读取；
- Docker Backend 对宿主 Bag 根目录的 bind mount。

## 2. Schema 字段

```json
{
  "storage": {
    "bag_storage_root": "/home/nvidia/BAG_STORAGE"
  }
}
```

| 字段 | 类型 | 约束 | 影响模块 |
|---|---|---|---|
| `storage.bag_storage_root` | string | 规范化绝对路径；长度 2–4096；禁止根目录、逗号、换行、NUL、`.`/`..` 路径段 | `teleop`, `camera`, `backend` |

Schema 节点包含：

```json
{
  "x-restart-modules": ["teleop", "camera", "backend"]
}
```

## 3. 修改流程

先读取当前 revision 和机器人型号，再验证：

```http
POST /api/v1/config/validate
Content-Type: application/json
```

```json
{
  "base_revision": 12,
  "schema_version": 1,
  "expected_robot_model": "pro_m6s_lite_615_new",
  "patch": {
    "storage": {
      "bag_storage_root": "/home/nvidia/BAG_STORAGE"
    }
  }
}
```

验证通过后，将相同请求体发送至：

```http
PATCH /api/v1/config
```

返回的 `affected_modules` 为：

```json
["teleop", "camera", "backend"]
```

最后按既有流程检查 `GET /api/v1/config/apply-readiness`，并提交：

```http
POST /api/v1/config/apply
```

```json
{"revision":13,"confirm":true}
```

## 4. 应用语义

1. PATCH 原子保存新 revision 并生成包含 `BAG_STORAGE_ROOT` 的 `runtime.env`，但不立即切换；
2. apply 通过 423 安全门禁后切换 `generated/current`；
3. Teleop 和 Camera 重启，ROS 录制节点与相机录像配置读取新目录；
4. Backend 在响应发出后重启；宿主启动器先读取 current `runtime.env`，再用新目录构造 Docker bind mount；
5. 新 Backend 启动后，`GET /api/v1/replay/bags` 从新目录枚举。

## 5. 默认值与兼容性

- 首次导入时优先使用 `/etc/apex/apex.env` 中已有的 `BAG_STORAGE_ROOT`；
- 没有已有值时，默认使用 `/media/<运行用户>/BAG_STORAGE`；
- 旧 `config.yaml` 缺少 `storage` 时由兼容填充逻辑补齐，不覆盖其他客户字段；
- `null` patch 将该字段恢复为 Backend 当前运行环境的默认值；
- token/unsecured、423、409、413、revision、apply 顺序和失败恢复保持不变。
