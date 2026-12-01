# API 更新：运行路径、安全模式与相机槽位

文档版本：1.0
发布日期：2026-09-11
API：`v1`
适用版本：`v1.0.8.53pro-3` 后续构建

## 1. 更新摘要

本次修复三个配置闭环问题：

1. 分离 Host 与 Docker Container 的生成配置路径；
2. 现场局域网默认安全模式改为 `unsecured`，与当前前端能力一致；
3. 相机配置新增每路启用开关和旋转 180° 开关。

## 2. Host 与 Container 路径分离

`runtime.env` 不再写入下列执行环境专属路径：

- `APEX_CONFIG_DIR`；
- `APEX_ROBOT_CONFIG_FILE`；
- `APEX_TELEOP_CONFIG_FILE`；
- `APEX_QP_CONFIG_FILE`；
- `APEX_QP_TASKS_FILE`；
- `APEX_CAMERA_CONFIG_FILE`；
- `APEX_TOOL_CONFIG_FILE`；
- `APEX_DM_GRIPPER_CONFIG`。

Host 的 `/etc/apex/apex_ros_env.sh` 使用宿主配置根目录派生
`generated/current/*.yaml`；Container entrypoint 使用 `/config` 独立派生同名文件。
入口脚本也会覆盖旧 revision 遗留的 `/config` 路径，确保升级兼容。

`qp_controller.yaml` 也不再内嵌 `ik_tasks_file=/config/...`。Host Teleop launch 从
入口派生的 `APEX_QP_TASKS_FILE` 注入 QP 参数，避免 Docker 渲染后 Host QP 仍访问
容器路径。

这部分不改变前端请求或响应结构。

## 3. 默认安全模式

新默认值：

```bash
APEX_CONFIG_ALLOW_UNSECURED_WRITES=1
```

因此：

```json
{"security_mode":"unsecured"}
```

PATCH、apply、rollback 默认不需要 `X-Apex-Config-Token`。前端不得因为没有 token
而禁用写入口，但仍必须完整处理 423、409、413、revision 冲突和 apply 失败恢复。

如未来前端完成 token 支持，可在安装或升级时显式设置：

```bash
APEX_CONFIG_ALLOW_UNSECURED_WRITES=0
```

此时只有配置了有效服务端 token 才返回 `security_mode=token`，写请求缺少或携带
错误 token 时返回 401；若服务端没有配置 token，则返回
`security_mode=writes-disabled`，写请求返回 503。401/503 仅在 token 模式开关关闭
unsecured 写入时可达。升级安装会把上一版自动生成的默认 `0` 迁移为 `1`；运维
显式传入 `0` 可保留 token 模式。

## 4. 相机槽位字段

配置路径：

```json
{
  "camera": {
    "slots": {
      "head_left":  {"enabled": true, "flip_180": true},
      "head_right": {"enabled": true, "flip_180": true},
      "wrist_left": {"enabled": true, "flip_180": true},
      "wrist_right":{"enabled": true, "flip_180": true}
    }
  }
}
```

| 字段 | 类型 | 含义 |
|---|---|---|
| `camera.slots.<slot>.enabled` | boolean | `false` 时生成 `source: none`，不启动该相机 |
| `camera.slots.<slot>.flip_180` | boolean | 映射到 GMSL `flip_method`，控制画面旋转 180° |

合法 `<slot>` 固定为：`head_left`、`head_right`、`wrist_left`、`wrist_right`。
至少必须启用一路相机；全部关闭时 validate/PATCH 返回 `400 invalid_request`，错误
路径为 `camera.slots`，错误码为 `minimum_enabled`。

首次导入旧配置时，Backend 优先读取安装后的 `quad_quickview.yaml`。已有
`config.yaml` 升级但缺少 `camera.slots` 时，则按其中的 `robot_platform` 和
`wrist_camera` 补齐与安装器一致的挂载方向：Pro+SHW5G 四路翻转，Pro+D405GA
四路不翻转，Gento 头部不翻转、腕部翻转。已存在的客户槽位值不会被迁移覆盖。

## 5. PATCH 示例

关闭右腕相机并取消左头相机的 180° 翻转：

```json
{
  "base_revision": 13,
  "schema_version": 1,
  "expected_robot_model": "pro_m6s_lite_615_new",
  "patch": {
    "camera": {
      "slots": {
        "head_left": {"flip_180": false},
        "wrist_right": {"enabled": false}
      }
    }
  }
}
```

返回 `affected_modules=["camera"]`。apply 通过既有安全检查后重启 Camera：

```yaml
camera:
  head_left:
    flip_method: false
  wrist_right:
    flip_method: true
    source: none
```

重新启用某路时只需提交 `enabled:true`；Backend 会按 `compute_platform` 与
`wrist_camera` 重新生成正确的 CSI/V4L2 source，前端无需知道具体设备编号。
